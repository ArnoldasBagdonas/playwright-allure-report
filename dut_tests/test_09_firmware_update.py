import allure
import pytest

from scripts.harness.bench import attach_observation, journey_story, step


@journey_story(__file__)
@allure.title("Apply a firmware update and {decision} its trial")
@pytest.mark.parametrize("bench_scope", ["management"], indirect=True)
@pytest.mark.parametrize("decision", ["revert", "confirm"])
def test_firmware_update_trial(firmware_update, webui, decision):
    update = firmware_update
    with step(
        "1. Upload release B and reconnect to its firmware trial",
        expected="The inactive bank boots the approved update and requests an administrator decision.",
    ):
        webui.administration.open()
        webui.observer.capture_full_page("1.1", "Firmware and bank before selecting the update")
        update.select(update.target)
        webui.observer.capture_full_page("1.2", "Approved release B package selected")
        update.start_upload()
        trial = update.join_trial(update.target, update.target_bank)
        webui.observer.capture_full_page("1.3", "Release B running in its firmware trial")
        attach_observation("Trial firmware", trial)
        assert trial["state"] == "trial"
        assert trial["active_bank"] == update.target_bank
        assert trial["version"] == update.target.version
        assert trial["confirm_remaining"] > 0
        if update.target.expected_linux_release:
            webui.diagnostics.open()
            observed = webui.diagnostics.read_linux_kernel().strip()
            attach_observation("Trial Linux kernel", {"expected": update.target.expected_linux_release, "observed": observed})
            assert observed == update.target.expected_linux_release

    with step(
        "2. Decide the firmware trial and verify the running release",
        expected="Rollback returns to release A, or confirmation keeps release B idle on the new bank.",
    ):
        webui.observer.capture_full_page("2.1", "Firmware trial decision before submission")
        confirmed = update.decide_trial(decision)
        webui.overview.open()
        webui.observer.capture_full_page("2.2", "Fresh administrator session after the firmware decision")
        webui.administration.open()
        webui.observer.capture_full_page("2.3", "Active bank and release after the firmware decision")
        attach_observation("Firmware decision outcome", confirmed)
        expected = (update.target_bank, update.target.version) if decision == "confirm" else (
            update.starting_bank, update.starting.version)
        assert (confirmed["active_bank"], confirmed["version"]) == expected
        assert confirmed["state"] == "idle"
        assert confirmed["confirm_remaining"] == 0
