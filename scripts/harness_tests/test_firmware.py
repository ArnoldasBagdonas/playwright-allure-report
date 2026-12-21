import hashlib
import json
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from scripts.harness.firmware import FirmwareLoginRejected, FirmwareRelease, FirmwareUpdate
from scripts.harness.fixtures import commissioned_change


def test_release_rejects_a_package_changed_after_commissioning(tmp_path):
    original = b"commissioned release"
    package = tmp_path / "firmware-update.bin"
    package.write_bytes(original)
    (tmp_path / "build-manifest.json").write_text(json.dumps({
        "firmware_update": {
            "enabled": True,
            "format": 1,
            "file": package.name,
            "version": "starting",
            "uid": "123456789abc",
            "sha256": hashlib.sha256(original).hexdigest(),
            "size": len(original),
        },
    }))
    release = FirmwareRelease.load(tmp_path)
    assert release.package == package

    package.write_bytes(original.upper())
    with pytest.raises(ValueError, match="differs from its manifest"):
        release.verify()


@pytest.mark.parametrize(
    ("case", "after_sign_in", "decision"),
    [
        ("open trial", ("trial", "B", "target"), "revert"),
        ("confirmed target", ("idle", "B", "target"), "confirm"),
        ("expired trial", ("idle", "A", "starting"), None),
    ],
)
def test_teardown_restores_and_measures_the_starting_bank(case, after_sign_in, decision, monkeypatch):
    starting, target = Mock(version="starting"), Mock(version="target")
    router = Mock(reference={"active_bank": "A"})
    update = FirmwareUpdate(router, starting, target)
    state, bank, version = after_sign_in
    first = {"state": "idle" if case == "confirmed target" else "trial", "active_bank": "B", "version": "target"}
    refreshed = {"state": state, "active_bank": bank, "version": version}
    returned = {"state": "idle", "active_bank": "A", "version": "starting"}
    update.wait = Mock(side_effect=[first, refreshed, returned])
    update.select = Mock()
    update.start_upload = Mock()
    update.join_trial = Mock()
    verify = Mock()
    monkeypatch.setattr("scripts.harness.firmware.verify_expected_firmware", verify)

    update.restore()

    assert update.wait.call_args_list == [
        call(("idle", "trial")),
        call(("idle", "trial")),
        call(("idle",), bank="A", version="starting"),
    ]
    if decision is None:
        router.web_ui.administration.decide_firmware_trial.assert_not_called()
    else:
        router.web_ui.administration.decide_firmware_trial.assert_called_once_with(decision)
    if decision == "confirm":
        update.select.assert_called_once_with(starting)
        update.start_upload.assert_called_once_with()
        update.join_trial.assert_called_once_with(starting, "A")
    else:
        update.select.assert_not_called()
        update.start_upload.assert_not_called()
    verify.assert_called_once_with(router)


def test_failed_firmware_teardown_keeps_the_recovery_marker(tmp_path):
    starting, target = Mock(version="starting"), Mock(version="target")
    marker = tmp_path / "device.recovery.json"
    router = SimpleNamespace(
        web_ui=Mock(), reference={"active_bank": "B", "settings_sha256": "measured-settings"}, marker=marker,
    )
    update = FirmwareUpdate(router, starting, target)
    update.wait = Mock(return_value={"state": "idle", "active_bank": "A", "version": "unexpected"})

    with pytest.raises(RuntimeError, match="Unexpected firmware"):
        with commissioned_change(router, "firmware update", active_bank=update.starting_bank):
            update.restore()

    assert json.loads(marker.read_text()) == {
        "operation": "firmware update", "before": "measured-settings", "active_bank": "B",
    }
    router.web_ui.administration.decide_firmware_trial.assert_not_called()


def test_upload_that_returns_to_idle_stops_with_a_specific_error():
    router = Mock(reference={"active_bank": "A"})
    router.management.read_response.return_value = {"http_status": 200, "body": {"state": "idle"}}
    update = FirmwareUpdate(router, Mock(version="starting"), Mock(version="target"))

    with pytest.raises(RuntimeError, match="upload ended before the target bank entered a trial"):
        update.join_trial(update.target, update.target_bank)

    router.web_ui.sign_in.assert_not_called()


def test_upload_progress_is_reported_until_the_expected_bank_boots(monkeypatch, caplog):
    router = Mock(reference={"active_bank": "A"})
    update = FirmwareUpdate(router, Mock(version="starting"), Mock(version="target"))
    states = [
        {"state": "uploading", "uploaded": 32768, "total": 65536},
        {"state": "trial", "active_bank": "B", "version": "target"},
    ]
    router.management.read_response.side_effect = [{"http_status": 200, "body": state} for state in states]
    monkeypatch.setattr("scripts.harness.firmware.time.sleep", Mock())

    with caplog.at_level("INFO", logger="scripts.harness.firmware"):
        result = update.join_trial(update.target, update.target_bank)

    assert result == states[-1]
    assert "Firmware upload: 32,768 of 65,536 bytes" in caplog.text
    router.web_ui.sign_in.assert_called_once_with()


def test_unconfirmed_firmware_that_rejects_login_restores_the_original_bank(monkeypatch):
    router = Mock(reference={"active_bank": "A"})
    update = FirmwareUpdate(router, Mock(version="starting"), Mock(version="target"))
    update.wait = Mock(side_effect=[FirmwareLoginRejected("rejected"), {"state": "idle", "active_bank": "A"}])
    verify = Mock()
    monkeypatch.setattr("scripts.harness.firmware.verify_expected_firmware", verify)

    update.restore()

    router.reboot.assert_called_once_with()
    update.wait.assert_called_with(("idle",), bank="A", version="starting", recovering=True)
    verify.assert_called_once_with(router)
