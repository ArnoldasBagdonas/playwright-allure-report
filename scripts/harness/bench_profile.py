"""Load a bench profile while retaining support for existing flat profiles."""
import json


def read_bench_profile(path):
    config = json.loads(path.read_text())
    if "dut" not in config:
        return config

    dut = config.pop("dut")
    management = dut["management"]
    ipv4 = management.get("connect_ipv4")
    hostname = management.get("discover_mdns_hostname")
    if bool(ipv4) == bool(hostname):
        raise ValueError("Set exactly one of dut.management.connect_ipv4 or discover_mdns_hostname")
    entry = management.get("browser_entry", "hostname")
    if entry not in {"hostname", "ipv4"}:
        raise ValueError("dut.management.browser_entry must be hostname or ipv4")

    service = config.pop("test_service")
    listeners = service["https_listeners"]
    addresses = listeners["bind_ipv4"]
    config.update(
        management_ip=ipv4,
        mdns_hostname=hostname,
        management_link=management["router_link"],
        certificate_name=management["tls_server_name"],
        ip_entry=entry == "ipv4",
        usb_port=dut["serial_device"],
        baseline_file=dut.get("expected_state_file", "expected-dut-state.json"),
        dns_name=service["dns_record_name"],
        addresses={"A": addresses["primary"], "B": addresses["alternate"]},
        port=listeners["port"],
    )
    if "ca_file" in management:
        config["management_ca"] = management["ca_file"]
    if uplink := config.pop("wifi_uplink", None):
        config["hotspot_interface"] = uplink["bench_ap_interface"]
    if client := config.pop("dut_ap_client", None):
        config["peer"] = {
            "interface": client["wifi_interface"],
            "dns": client["dns_and_gateway_ipv4"],
            "bssid": client["expected_dut_ap_bssid"],
        }
        if "ssh_target" in client:
            config["peer"]["ssh"] = client["ssh_target"]
        if "command_prefix" in client:
            config["peer"]["prefix"] = client["command_prefix"]
    return config
