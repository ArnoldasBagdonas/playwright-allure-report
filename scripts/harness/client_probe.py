"""Observe the physical client's Wi-Fi, DNS, route and one controlled HTTPS response."""
import http.client
import json
import re
import socket
import ssl
import subprocess
import sys


def output(*args):
    return subprocess.check_output(args, text=True, timeout=5)


def route_to(address, interface=None):
    command = ["ip", "-j", "route", "get", address]
    if interface:
        command.extend(["oif", interface])
    return json.loads(output(*command))[0]


def connect(address, port, source, interface=None):
    if not interface:
        return socket.create_connection((address, port), 4, source_address=(source, 0))
    raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        raw.settimeout(4)
        raw.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, interface.encode() + b"\0")
        raw.bind((source, 0))
        raw.connect((address, port))
    except BaseException:
        raw.close()
        raise
    return raw


def probe(spec):
    interface = spec["interface"]
    link = output("iw", "dev", interface, "link")
    association = re.search(r"Connected to ([0-9a-f:]+)", link, re.I)
    ssid = re.search(r"^[ \t]*SSID: (.*)$", link, re.M)
    observed = {"bssid": association[1].lower() if association else None, "ssid": ssid[1] if ssid else None}
    # Avoid sending a probe outside the designated network. Return the actual field
    # at each boundary, so pytest can identify exactly which hop was different.
    if observed["bssid"] != spec["bssid"].lower():
        return observed
    if spec.get("ssid") and observed["ssid"] != spec["ssid"]:
        return observed
    bound_interface = interface if spec.get("bind_to_interface") else None
    dns_route = route_to(spec["dns"])
    observed["dns_interface"] = dns_route.get("dev")
    if observed["dns_interface"] != interface:
        return observed
    dns_command = ["dig", "+time=2", "+tries=1", "+short"]
    if bound_interface:
        dns_command.extend(["-b", dns_route["prefsrc"]])
    observed["answers"] = output(*dns_command, "@" + spec["dns"], spec["name"], "A").splitlines()
    if len(observed["answers"]) != 1 or observed["answers"][0] not in spec["addresses"]:
        return observed
    address = observed["answers"][0]
    route = route_to(address, bound_interface)
    observed.update(https_interface=route.get("dev"), gateway=route.get("gateway"), dns_answer=address)
    if observed["https_interface"] != interface or observed["gateway"] != spec["dns"]:
        return observed
    context = ssl.create_default_context(cadata=spec["ca"])
    with connect(address, spec["port"], route["prefsrc"], bound_interface) as raw:
        with context.wrap_socket(raw, server_hostname=spec["name"]) as tls:
            tls.sendall(f"GET /probe/{spec['nonce']} HTTP/1.0\r\nHost: {spec['name']}\r\n\r\n".encode())
            response = http.client.HTTPResponse(tls)
            response.begin()
            observed["http_status"] = response.status
            if response.status == 200:
                observed.update(json.loads(response.read()))
    return observed


if __name__ == "__main__":
    try:
        observation = probe(json.load(sys.stdin))
    except (OSError, ValueError, subprocess.SubprocessError, http.client.HTTPException) as error:
        observation = {"transport_error": type(error).__name__}
    print(json.dumps(observation))
