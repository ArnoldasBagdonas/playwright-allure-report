import json
from unittest.mock import Mock

import pytest

from scripts.harness import client_probe


@pytest.mark.parametrize("fault,field,expected", [
    ("bssid", "bssid", "02:00:00:00:00:02"),
    ("dns_route", "dns_interface", "eth0"),
    ("https_route", "gateway", "192.0.2.99"),
    ("answer", "answers", ["203.0.113.9"]),
])
def test_peer_records_the_field_that_prevented_an_https_request(monkeypatch, fault, field, expected):
    # Arrange a single discrepant observation on an otherwise controlled network.
    access_point = "02:00:00:00:00:01"
    dns_server = "192.0.2.1"
    endpoint = "198.51.100.10"
    commands = []

    def read_command(*args):
        commands.append(args)
        if args[0] == "iw":
            return "Connected to " + ("02:00:00:00:00:02" if fault == "bssid" else access_point)
        if args[0] == "dig":
            return "203.0.113.9" if fault == "answer" else endpoint
        if args[-1] == dns_server:
            return json.dumps([{"dev": "eth0" if fault == "dns_route" else "wlan0"}])
        return json.dumps([{"dev": "wlan0", "gateway": "192.0.2.99" if fault == "https_route" else dns_server}])

    connect = Mock()
    monkeypatch.setattr(client_probe, "output", read_command)
    monkeypatch.setattr(client_probe.socket, "create_connection", connect)
    settings = dict(interface="wlan0", bssid=access_point, dns=dns_server,
                    name="qa.home.arpa", addresses=[endpoint])

    # Act. The probe returns the observations gathered before leaving the allowed path.
    observed = client_probe.probe(settings)

    # Assert at the caller, including the absence of an outbound connection.
    assert observed[field] == expected
    assert connect.call_count == 0
    for command in commands:
        if command[0] == "ip":
            assert command[:4] == ("ip", "-j", "route", "get")
