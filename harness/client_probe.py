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


def route_to(address):
    return json.loads(output("ip", "-j", "route", "get", address))[0]


def probe(spec):
    interface = spec["interface"]
    association = re.search(r"Connected to ([0-9a-f:]+)", output("iw", "dev", interface, "link"), re.I)
    observed = {"bssid": association[1].lower() if association else None}
    # Avoid sending a probe outside the designated network. Return the actual field
    # at each boundary, so pytest can identify exactly which hop was different.
    if observed["bssid"] != spec["bssid"].lower():
        return observed
    observed["dns_interface"] = route_to(spec["dns"]).get("dev")
    if observed["dns_interface"] != interface:
        return observed
    observed["answers"] = output("dig", "+time=2", "+tries=1", "+short",
                                 "@" + spec["dns"], spec["name"], "A").splitlines()
    if len(observed["answers"]) != 1 or observed["answers"][0] not in spec["addresses"]:
        return observed
    address = observed["answers"][0]
    route = route_to(address)
    observed.update(https_interface=route.get("dev"), gateway=route.get("gateway"), dns_answer=address)
    if observed["https_interface"] != interface or observed["gateway"] != spec["dns"]:
        return observed
    context = ssl.create_default_context(cadata=spec["ca"])
    with socket.create_connection((address, spec["port"]), 4, source_address=(route["prefsrc"], 0)) as raw:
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
