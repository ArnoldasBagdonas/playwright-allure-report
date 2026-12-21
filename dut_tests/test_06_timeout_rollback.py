import logging
import time

import allure
from playwright.sync_api import expect
import pytest

from scripts.harness.bench import step, journey_story, attach_observation


@pytest.mark.usefixtures("dns_endpoints", "confirmed_dns_record")
@journey_story(__file__)
@allure.title("Roll back unconfirmed settings after timeout [{param_id}]")
@pytest.mark.parametrize("bench_scope", ["management", "physical"], indirect=True)
def test_unconfirmed_dns_rolls_back(router, webui, client, receiver):
    if not router.physical:
        allure.dynamic.title("Close the browser and observe the router roll back its DNS settings [management]")
    hostname = router.dns_name
    primary, secondary = router.endpoint_addresses["A"], router.endpoint_addresses["B"]

    with step(
        "1. Try a different DNS destination and observe it during the trial",
        expected="The router publishes the trial DNS address and asks for confirmation.",
    ):
        webui.dns.open()
        assert webui.dns.read_edited_address(hostname) == primary
        assert router.observer.read_dns_address(hostname) == primary
        assert router.observer.read_status()["state"] == "idle"
        webui.observer.capture_full_page("1.1", "Confirmed primary DNS destination")
        webui.dns.set_record_address(hostname, secondary)
        webui.observer.capture_full_page("1.2", "Secondary destination entered before saving")
        assert webui.dns.read_edited_address(hostname) == secondary

        previous = router.observer.read_status()
        submitted = time.monotonic()
        response = webui.click_save_and_reboot()
        assert response["http_status"] == 200
        assert response["body"].get("ok") is True
        assert response["body"].get("state") == "queued"
        webui.observer.capture_full_page("1.3", "Save acknowledgement before restart", transient=True)
        trial = router.observer.wait_for_reboot(previous, submitted)
        assert trial["state"] == "awaiting_confirmation"
        assert trial["boot"] > previous["boot"] + 5
        assert trial["confirm_remaining"] > 0
        webui.sign_in()
        webui.dns.open()
        expect(webui.dns.get_published_address_cell(hostname)).to_be_visible()
        assert webui.dns.read_edited_address(hostname) == secondary
        assert webui.dns.read_published_address(hostname) == secondary
        webui.observer.capture_full_page("1.4", "Secondary destination published after reconnect")
        assert webui.is_trial_visible()
        assert router.observer.read_dns_address(hostname) == secondary
        if router.physical:
            request = client.send_dns_service_request(after_reboot=True)
            peer = router.config["peer"]
            assert request.get("transport_error") is None
            assert request.get("bssid") == peer["bssid"].lower()
            assert request.get("dns_interface") == peer["interface"]
            assert request.get("https_interface") == peer["interface"]
            assert request.get("gateway") == peer["dns"]
            assert request.get("answers") == [secondary]
            assert request.get("http_status") == 200
            assert request.get("label") == "B"
            assert request.get("nonce") == request["request_nonce"]
            receipt = receiver.observer.read_receipt(request["request_nonce"])
            assert receipt is not None, "No receiver recorded the client request"
            assert receipt["label"] == "B"
            assert receipt["source"] in router.wan_addresses

    with step(
        "2. Close the browser and observe the device deadline independently",
        expected="With the browser closed, the device reaches its own deadline, reboots and returns to idle.",
    ):
        webui.observer.capture_full_page("2.1", "Trial before leaving the DNS page")
        webui.overview.open()
        webui.observer.capture_full_page("2.2", "Countdown before closing the browser")
        deadline = trial["when"] + trial["confirm_remaining"]
        webui.shutdown()
        closed = time.monotonic()
        logging.getLogger(__name__).info(
            "Browser closed. Watching the router over Ethernet until rollback (about %.0f seconds remaining).",
            deadline - closed,
        )
        assert closed < deadline
        recovered = router.observer.wait_for_reboot(trial, closed, timeout=deadline - closed + 150)
        assert recovered["state"] == "idle"
        assert recovered["boot"] > trial["boot"] + 5
        countdown = [s["confirm_remaining"] for s in router.observer.samples
                     if s["when"] >= closed and s.get("state") == "awaiting_confirmation"
                     and s["transaction_id"] == trial["transaction_id"]]
        assert any(0 < seconds <= 15 for seconds in countdown)
        offset = recovered["boot"] - deadline
        attach_observation("Automatic recovery", {"boot_relative_to_deadline_s": offset,
                           "management_recovery_s": recovered["when"] - deadline, "countdown_s": countdown})
        assert -6 <= offset <= 30
        webui.sign_in()
        webui.overview.open()
        webui.observer.capture_full_page("2.3", "Fresh session after the device's own rollback")

    with step(
        "3. Sign in again and use the original destination after automatic rollback",
        expected="A fresh session shows the original DNS address. In physical scope, the client reaches it.",
    ):
        webui.observer.capture_full_page("3.1", "Overview after fresh sign-in")
        assert not webui.is_trial_visible()
        webui.dns.open()
        webui.observer.capture_full_page("3.2", "Restored primary record before resolving")
        assert webui.dns.read_edited_address(hostname) == primary
        assert webui.dns.read_published_address(hostname) == primary
        assert router.observer.read_dns_address(hostname) == primary
        if router.physical:
            request = client.send_dns_service_request(after_reboot=True)
            peer = router.config["peer"]
            assert request.get("transport_error") is None
            assert request.get("bssid") == peer["bssid"].lower()
            assert request.get("dns_interface") == peer["interface"]
            assert request.get("https_interface") == peer["interface"]
            assert request.get("gateway") == peer["dns"]
            assert request.get("answers") == [primary]
            assert request.get("http_status") == 200
            assert request.get("label") == "A"
            assert request.get("nonce") == request["request_nonce"]
            receipt = receiver.observer.read_receipt(request["request_nonce"])
            assert receipt is not None, "No receiver recorded the client request"
            assert receipt["label"] == "A"
            assert receipt["source"] in router.wan_addresses
        webui.wait_for_refresh()
        webui.observer.capture_full_page("3.3", "Original destination with no pending decision")
        assert not webui.is_draft_visible()
        assert not webui.is_trial_visible()

    if webui.observer.reference_dir:
        with allure.step("Compare the captured pages with the reviewed reference images"):
            for checkpoint, image in webui.observer.comparisons.items():
                assert image.reference_size is not None, f"Missing reference for {checkpoint}"
                assert image.actual_size == image.reference_size, f"Page dimensions changed at {checkpoint}"
                assert image.changed_pixels == 0, f"Inspect the pixel difference at {checkpoint}"
