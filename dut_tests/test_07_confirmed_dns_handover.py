import logging
import time

import allure
import pytest

from scripts.harness.bench import step, journey_story


@pytest.mark.usefixtures("dns_endpoints", "confirmed_dns_record")
@journey_story(__file__)
@allure.title("When an administrator confirms a DNS change, the next administrator sees the new address after reboot [{param_id}]")
@pytest.mark.parametrize("bench_scope", ["management", "physical"], indirect=True)
def test_next_administrator_sees_confirmed_dns_address(router, webui, client, receiver):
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
        assert response["body"].get("ok") is True
        assert response["body"].get("state") == "queued"
        trial = router.observer.wait_for_reboot(previous, submitted)
        assert trial["state"] == "awaiting_confirmation"
        assert trial["boot"] > previous["boot"] + 5
        assert trial["confirm_remaining"] > 0
        webui.sign_in()
        webui.dns.open()
        webui.observer.capture_full_page("1.3", "Published service record after Save and reboot")
        assert webui.is_trial_visible()
        assert webui.dns.read_edited_address(hostname) == new_address
        assert webui.dns.read_published_address(hostname) == new_address
        assert router.observer.read_dns_address(hostname) == new_address
        if router.physical:
            request = client.send_dns_service_request(after_reboot=True)
            peer = router.config["peer"]
            assert request.get("transport_error") is None
            assert request.get("bssid") == peer["bssid"].lower()
            assert request.get("dns_interface") == peer["interface"]
            assert request.get("https_interface") == peer["interface"]
            assert request.get("gateway") == peer["dns"]
            assert request.get("answers") == [new_address]
            assert request.get("http_status") == 200
            assert request.get("label") == "B"
            assert request.get("nonce") == request["request_nonce"]
            receipt = receiver.observer.read_receipt(request["request_nonce"])
            assert receipt is not None, "No receiver recorded the client request"
            assert receipt["label"] == "B"
            assert receipt["source"] in router.wan_addresses

    with step(
        "2. Keep the new settings and restart the router independently",
        expected="The device confirms persistent storage and returns to idle after the independent restart.",
    ):
        first_admin_context = webui.context
        webui.observer.capture_full_page("2.1", "New DNS address during the trial")
        webui.overview.open()
        webui.observer.capture_full_page("2.2", "Keep these settings available before confirmation")
        response = webui.click_keep_these_settings()
        assert response["http_status"] == 200
        assert response["posted"] == str(trial["transaction_id"])
        assert response["body"].get("ok") is True
        assert response["body"].get("state") == "confirmed"
        assert response["body"].get("storage") == "eeprom"
        webui.wait_for_refresh()
        webui.observer.capture_full_page("2.3", "Settings confirmed before the independent restart")
        assert not webui.is_trial_visible()
        confirmed = router.observer.read_status()
        assert confirmed["state"] == "idle"
        webui.shutdown()
        reset_at = time.monotonic()
        router.reboot()
        restarted = router.observer.wait_for_reboot(confirmed, reset_at)
        assert restarted["state"] == "idle"
        assert restarted["boot"] > confirmed["boot"] + 5

    with step(
        "3. Sign in as the next administrator and read the published service address",
        expected="The next administrator sees the intended new address in the published DNS table.",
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
        assert published_address == new_address, observation
        assert webui.dns.read_edited_address(hostname) == new_address
        assert not webui.is_draft_visible()
        assert router.observer.read_dns_address(hostname) == new_address
        if router.physical:
            request = client.send_dns_service_request(after_reboot=True)
            peer = router.config["peer"]
            assert request.get("transport_error") is None
            assert request.get("bssid") == peer["bssid"].lower()
            assert request.get("dns_interface") == peer["interface"]
            assert request.get("https_interface") == peer["interface"]
            assert request.get("gateway") == peer["dns"]
            assert request.get("answers") == [new_address]
            assert request.get("http_status") == 200
            assert request.get("label") == "B"
            assert request.get("nonce") == request["request_nonce"]
            receipt = receiver.observer.read_receipt(request["request_nonce"])
            assert receipt is not None, "No receiver recorded the client request"
            assert receipt["label"] == "B"
            assert receipt["source"] in router.wan_addresses

    if webui.observer.reference_dir:
        with allure.step("Compare the captured pages with the reviewed reference images"):
            for checkpoint, image in webui.observer.comparisons.items():
                assert image.reference_size is not None, f"Missing reference for {checkpoint}"
                assert image.actual_size == image.reference_size, f"Page dimensions changed at {checkpoint}"
                assert image.changed_pixels == 0, f"Inspect the pixel difference at {checkpoint}"
