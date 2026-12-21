import hashlib
import json
from unittest.mock import Mock

import pytest

from scripts.harness import recovery
from scripts.harness.baseline import digest


@pytest.mark.parametrize("measured_rootfs", ["expected rootfs", "different rootfs"])
def test_recovery_archives_only_when_the_full_bench_matches(tmp_path, monkeypatch, measured_rootfs):
    profile = tmp_path / "bench.json"
    config = {
        "certificate_name": "router.example",
        "management_link": "ethernet",
        "state_dir": str(tmp_path),
    }
    settings = {"ETH_METRIC": "1"}
    profile.write_text(json.dumps(config))
    reference = {
        "settings_sha256": digest(settings),
        "partition_sha256": {"linux": "expected kernel", "rootfs": "expected rootfs"},
        "active_bank": "A", "firmware_version": "commissioned",
    }
    (tmp_path / "bench.baseline.json").write_text(json.dumps(reference))
    identity = hashlib.sha256(config["certificate_name"].encode()).hexdigest()[:24]
    marker = tmp_path / f"{identity}.recovery.json"
    saved = {"operation": "routing priorities", "before": reference["settings_sha256"]}
    marker.write_text(json.dumps(saved))
    api = Mock(ip="192.0.2.6")
    api.status.return_value = {"state": "idle", "ethernet": {"address": api.ip}}
    api.public_settings.return_value = settings
    api.get.return_value = {"state": "idle", "active_bank": "A", "version": "commissioned"}
    monkeypatch.setattr(recovery, "ManagementApi", lambda config: api)
    monkeypatch.setattr(recovery, "active_image_fingerprints",
                        lambda config: {"linux": "expected kernel", "rootfs": measured_rootfs})

    if measured_rootfs != reference["partition_sha256"]["rootfs"]:
        with pytest.raises(RuntimeError, match="hashes differ"):
            recovery.recover(profile)
        assert json.loads(marker.read_text()) == saved
    else:
        archive = recovery.recover(profile)
        assert not marker.exists()
        assert json.loads(archive.read_text()) == saved
        assert recovery.recover(profile) is None


def test_recovery_explains_an_unconfirmed_settings_trial():
    api = Mock()
    api.status.return_value = {"state": "awaiting_confirmation", "confirm_remaining": 103}

    with pytest.raises(RuntimeError, match=r"settings trial is active \(103s remaining when checked\)") as blocked:
        recovery.verify_idle_settings(api, {}, {}, {})

    assert "Check the confirmation banner on the router Overview" in str(blocked.value)
    api.public_settings.assert_not_called()


def test_recovery_identifies_the_leftover_test_dns_record():
    name = "qa-service.home.arpa"
    commissioned = {"DNS_RECORDS": "", "ETH_METRIC": "1"}
    actual = dict(commissioned, DNS_RECORDS=f"{name},192.0.2.6")
    saved = {"name": name, "dns_hash": digest("")}
    reference = {"settings_sha256": digest(commissioned)}

    error = recovery.describe_settings_difference(actual, saved, reference, "192.0.2.20")

    assert f"Temporary DNS record {name} is still present" in error
    assert "sign in to the edge router ui at https://192.0.2.20/" in error.lower()
    assert "In DNS, select Remove" in error
    assert "Save and reboot" in error
    assert "Keep these settings" in error


def test_recovery_names_the_management_check_when_https_times_out():
    api = Mock(ip="192.0.2.6")
    api.status.side_effect = TimeoutError("timed out")

    with pytest.raises(RuntimeError, match="Could not read router settings status over HTTPS at 192.0.2.6") as blocked:
        recovery.verify_idle_settings(api, {}, {}, {})

    assert "Check the management link" in str(blocked.value)
