import json
from pathlib import Path

import pytest

from scripts.harness.bench_profile import read_bench_profile


PROFILE_EXAMPLE = Path(__file__).resolve().parents[2] / "bench.example.json"


def test_grouped_bench_profile_maps_to_existing_harness_settings():
    example = json.loads(PROFILE_EXAMPLE.read_text())
    profile = read_bench_profile(PROFILE_EXAMPLE)

    assert profile["management_ip"] == example["dut"]["management"]["connect_ipv4"]
    assert profile["baseline_file"] == example["dut"]["expected_state_file"]
    assert profile["dns_name"] == example["test_service"]["dns_record_name"]
    assert profile["addresses"]["B"] == example["test_service"]["https_listeners"]["bind_ipv4"]["alternate"]
    assert profile["firmware_update"] == example["firmware_update"]


def test_profile_can_discover_management_over_mdns(tmp_path):
    example = json.loads(PROFILE_EXAMPLE.read_text())
    management = example["dut"]["management"]
    management["discover_mdns_hostname"] = "edge-router.local"
    path = tmp_path / "bench.json"
    path.write_text(json.dumps(example))

    with pytest.raises(ValueError, match="Set exactly one"):
        read_bench_profile(path)

    del management["connect_ipv4"]
    management["browser_entry"] = "ipv4"
    path.write_text(json.dumps(example))

    profile = read_bench_profile(path)
    assert profile["management_ip"] is None
    assert profile["mdns_hostname"] == "edge-router.local"
    assert profile["ip_entry"]


def test_legacy_flat_bench_profile_retains_its_configuration(tmp_path):
    previous = {"management_ip": "192.0.2.6", "dns_name": "qa.home.arpa", "state_dir": "/tmp/existing-bench"}
    path = tmp_path / "bench.local.json"
    path.write_text(json.dumps(previous))

    assert read_bench_profile(path) == previous
