import json
from unittest.mock import Mock

import pytest

from scripts.harness import client_probe


@pytest.mark.parametrize("fault,field,expected", [
    ("bssid", "bssid", "02:00:00:00:00:02"),
    ("ssid", "ssid", "unexpected-ap"),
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
            bssid = "02:00:00:00:00:02" if fault == "bssid" else access_point
            ssid = "unexpected-ap" if fault == "ssid" else "test-ap"
            return f"Connected to {bssid}\n\tSSID: {ssid}\n"
        if args[0] == "dig":
            return "203.0.113.9" if fault == "answer" else endpoint
        if args[-1] == dns_server:
            return json.dumps([{"dev": "eth0" if fault == "dns_route" else "wlan0"}])
        return json.dumps([{"dev": "wlan0", "gateway": "192.0.2.99" if fault == "https_route" else dns_server}])

    connect = Mock()
    monkeypatch.setattr(client_probe, "output", read_command)
    monkeypatch.setattr(client_probe.socket, "create_connection", connect)
    settings = dict(interface="wlan0", bssid=access_point, ssid="test-ap", dns=dns_server,
                    name="qa.home.arpa", addresses=[endpoint])

    # Act. The probe returns the observations gathered before leaving the allowed path.
    observed = client_probe.probe(settings)

    # Assert at the caller, including the absence of an outbound connection.
    assert observed[field] == expected
    assert connect.call_count == 0
    for command in commands:
        if command[0] == "ip":
            assert command[:4] == ("ip", "-j", "route", "get")


def test_local_peer_uses_the_usb_interface_for_the_https_route(monkeypatch):
    address = "198.51.100.10"
    interface = "wlan0"
    dns = "192.0.2.1"
    output = Mock(side_effect=[
        "Connected to 02:00:00:00:00:01",
        json.dumps([{"dev": interface, "prefsrc": "192.0.2.20"}]),
        address,
        json.dumps([{"dev": interface, "gateway": "192.0.2.99"}]),
    ])
    monkeypatch.setattr(client_probe, "output", output)

    observed = client_probe.probe(dict(
        interface=interface, dns=dns, bssid="02:00:00:00:00:01",
        name="qa.home.arpa", addresses=[address], bind_to_interface=True,
    ))

    assert observed["gateway"] == "192.0.2.99"
    assert output.call_args_list[2].args[:6] == ("dig", "+time=2", "+tries=1", "+short", "-b", "192.0.2.20")
    assert output.call_args_list[-1].args == ("ip", "-j", "route", "get", address, "oif", interface)


def test_local_https_socket_is_bound_before_dialing(monkeypatch):
    from unittest.mock import call

    from scripts.harness import peer_traffic

    raw = Mock()
    monkeypatch.setattr(client_probe.socket, "socket", Mock(return_value=raw))
    address, port, source, interface = "198.51.100.10", 8443, "192.0.2.20", "wlan0"
    expected = [
        call.settimeout(4),
        call.setsockopt(client_probe.socket.SOL_SOCKET, client_probe.socket.SO_BINDTODEVICE, b"wlan0\x00"),
        call.bind((source, 0)),
        call.connect((address, port)),
    ]

    assert client_probe.connect(address, port, source, interface) is raw
    assert raw.method_calls == expected
    raw.reset_mock()
    assert peer_traffic.open_client(address, port, source, interface) is raw
    assert raw.method_calls == expected


@pytest.mark.parametrize("first, attempts", [
    ({"transport_error": "TimeoutError"}, 2),
    ({"bssid": None}, 2),
    ({"bssid": "02:00:00:00:00:01", "answers": ["203.0.113.9"]}, 1),
])
def test_post_reboot_dns_probe_retries_only_link_errors(monkeypatch, first, attempts):
    from types import SimpleNamespace

    from scripts.harness import client

    second = {"http_status": 200, "receipt_label": "B"}
    probe = Mock(side_effect=[first, second])
    router = SimpleNamespace(config={"receiver_interface": "edgeqa-rx"},
                             endpoints=SimpleNamespace(collect_client_receipt=probe))
    attach = Mock()
    monkeypatch.setattr(client, "time", SimpleNamespace(monotonic=lambda: 0, sleep=Mock()))
    monkeypatch.setattr(client, "attach_observation", attach)

    result = client.NetworkClient(router).send_dns_service_request(after_reboot=True)

    assert probe.call_count == attempts
    assert result == (second if attempts == 2 else first)
    if attempts == 2:
        attach.assert_any_call("Physical client attempt during link recovery", first)
