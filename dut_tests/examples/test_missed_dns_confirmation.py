import logging
import time

import allure
import pytest

from scripts.harness.bench import step, attach_observation, journey_story


@pytest.mark.usefixtures("confirmed_dns_record")
@journey_story(__file__)
@allure.title("Failure demonstration — When an administrator skips confirmation, the persistence check detects the old DNS address")
@pytest.mark.failure_demonstration
@pytest.mark.parametrize("bench_scope", ["management"], indirect=True)
def test_persistence_check_detects_missed_dns_confirmation(router, webui):
    hostname = router.dns_name
    original_address = router.endpoint_addresses["A"]
    new_address = router.endpoint_addresses["B"]

    with step(
        "1. Move the service and read the published DNS record during its trial",
        expected="The published DNS address changes only after Save and reboot.",
    ):
        webui.dns.open()
        webui.observer.capture_full_page("1.1", "Published service record before editing")
        assert webui.dns.read_published_address(hostname) == original_address
        webui.dns.set_record_address(hostname, new_address)
        webui.observer.capture_full_page("1.2", "New address entered before saving")
        assert webui.dns.read_edited_address(hostname) == new_address
        assert webui.dns.read_published_address(hostname) == original_address
        previous = router.observer.read_status()
        submitted = time.monotonic()
        response = webui.click_save_and_reboot()
        assert response["http_status"] == 200
        assert response["body"].get("state") == "queued"
        trial = router.observer.wait_for_reboot(previous, submitted)
        assert trial["state"] == "awaiting_confirmation"
        assert trial["confirm_remaining"] > 0
        webui.sign_in()
        webui.dns.open()
        webui.observer.capture_full_page("1.3", "Published service record after Save and reboot")
        assert webui.dns.read_published_address(hostname) == new_address

    with step(
        "2. Leave the confirmation unanswered and observe automatic rollback",
        expected="The unanswered trial expires and the device reboots without an administrator action.",
    ):
        first_admin_context = webui.context
        webui.observer.capture_full_page("2.1", "New DNS address before leaving the trial")
        webui.overview.open()
        webui.observer.capture_full_page("2.2", "Keep these settings available before leaving")
        # Deliberately omit the first administrator's confirmation in this demonstration.
        # webui.click_keep_these_settings()
        deadline = trial["when"] + trial["confirm_remaining"]
        webui.observer.capture_full_page("2.3", "Unanswered confirmation immediately before closing the browser")
        webui.shutdown()
        closed = time.monotonic()
        logging.getLogger(__name__).info(
            "Browser closed. Watching the router over Ethernet until rollback (about %.0f seconds remaining).",
            deadline - closed,
        )
        assert closed < deadline
        recovered = router.observer.wait_for_reboot(trial, closed, timeout=deadline - closed + 150)
        assert recovered["state"] == "idle"
        countdown = [sample["confirm_remaining"] for sample in router.observer.samples
                     if sample["when"] >= closed and sample.get("state") == "awaiting_confirmation"
                     and sample["transaction_id"] == trial["transaction_id"]]
        boot_offset = recovered["boot"] - deadline
        attach_observation("Unconfirmed trial expired", {"remaining_seconds": countdown,
                           "boot_relative_to_deadline_seconds": boot_offset})
        assert any(0 < remaining <= 15 for remaining in countdown)
        assert -6 <= boot_offset <= 30

    with step(
        "3. Sign in as the next administrator and read the published service address",
        expected="The persistence check expects the new address. The deliberate omission leaves the old address visible.",
    ):
        webui.sign_in()
        assert webui.context is not first_admin_context
        webui.overview.open()
        webui.observer.capture_full_page("3.1", "Overview in a fresh administrator session")
        assert not webui.is_trial_visible()
        webui.dns.open()
        webui.observer.capture_full_page("3.2", "DNS table before the administrator refreshes it")
        webui.wait_for_refresh()
        published_address = webui.dns.read_published_address(hostname)
        webui.observer.capture_full_page("3.3", f"Published DNS table — {hostname} — {published_address}")
        observation = f"{hostname} — expected {new_address}, observed {published_address}"
        logging.getLogger(__name__).info(observation)
        allure.attach(observation, name="Expected and published IPv4 address",
                      attachment_type=allure.attachment_type.TEXT)
        assert published_address == original_address, "Automatic rollback did not restore the previous DNS address"
        assert published_address == new_address, f"Missed confirmation demonstration — {observation}"

    if webui.observer.reference_dir:
        with allure.step("Compare the captured pages with the reviewed reference images"):
            for checkpoint, image in webui.observer.comparisons.items():
                assert image.reference_size is not None, f"Missing reference for {checkpoint}"
                assert image.actual_size == image.reference_size, f"Page dimensions changed at {checkpoint}"
                assert image.changed_pixels == 0, f"Inspect the pixel difference at {checkpoint}"
