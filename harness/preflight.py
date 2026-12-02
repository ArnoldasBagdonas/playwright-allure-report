"""Read the route, neighbor and associated stations on the hotspot host."""
import ipaddress
import json
import re
import subprocess


def observe_hotspot(interface, address):
    if not address:
        return {"gateway": None, "neighbor_macs": [], "station_macs": []}
    address = str(ipaddress.IPv4Address(address))
    route = json.loads(subprocess.check_output(["ip", "-j", "route", "get", address]))[0]
    subprocess.run(["ping", "-n", "-c", "1", "-W", "1", "-I", route["dev"], address],
                   capture_output=True, timeout=3)
    neighbors = json.loads(subprocess.check_output(["ip", "-j", "neighbor", "show", "to", address,
                                                    "dev", route["dev"]]))
    stations = subprocess.run(["iw", "dev", interface, "station", "dump"], capture_output=True, text=True)
    return {"gateway": route.get("gateway"), "neighbor_macs": [n["lladdr"].lower() for n in neighbors if "lladdr" in n],
            "station_macs": [m.lower() for m in re.findall(r"^Station ([a-f0-9:]+) ", stations.stdout, re.M | re.I)]}
