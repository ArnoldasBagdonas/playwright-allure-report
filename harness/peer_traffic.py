"""Physical client worker. Each response records the accepting socket and WAN source."""
import http.client
import json
import re
import secrets
import socket
import ssl
import subprocess
import sys
import time


def output(*argv):
    return subprocess.check_output(argv, timeout=8, text=True).strip()


def main():
    spec = json.loads(sys.stdin.readline())
    connection = None
    address = spec["address"]
    context = ssl.create_default_context(cadata=spec["ca"])
    for sequence, line in enumerate(sys.stdin, start=1):
        operation = line.strip()
        result = {"sequence": sequence, "time": time.monotonic(), "request_id": secrets.token_hex(16)}
        try:
            route = json.loads(output("ip", "-j", "route", "get", address))[0]
            result.update(interface=route.get("dev"), gateway=route.get("gateway"), client_ip=route.get("prefsrc"))
            if spec.get("bssid"):
                match = re.search(r"Connected to ([0-9a-f:]+)", output("iw", "dev", spec["interface"], "link"), re.I)
                result["bssid"] = match[1].lower() if match else None
            if result["interface"] != spec["interface"] or result["gateway"] != spec["gateway"] or (
                    spec.get("bssid") and result["bssid"] != spec["bssid"].lower()):
                result["error"] = "Client route or association is outside the configured bench path"
            else:
                if operation == "fresh" or connection is None:
                    if connection:
                        connection.close()
                    raw = socket.create_connection((address, spec["port"]), timeout=4,
                                                   source_address=(result["client_ip"], 0))
                    connection = http.client.HTTPConnection(address, timeout=4)
                    connection.sock = context.wrap_socket(raw, server_hostname=spec["tls_name"])
                elif connection.sock is None:
                    raise ConnectionError("The persistent connection closed")
                connection.request("GET", "/reading/" + result["request_id"])
                response = connection.getresponse()
                result["http_status"] = response.status
                result["receipt"] = json.loads(response.read())
        except (ValueError, KeyError, OSError, subprocess.SubprocessError, http.client.HTTPException) as error:
            result["error"] = str(error)
            if connection:
                connection.close()
                connection = None
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
