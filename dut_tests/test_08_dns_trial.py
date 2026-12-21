import time

import allure
import pytest
from playwright.sync_api import expect

from scripts.harness.bench import attach_observation, journey_story, step


@pytest.mark.usefixtures("dns_endpoints", "confirmed_dns_record")
@journey_story(__file__)
@allure.title("Preview a DNS change, try the new destination and restore the original service [{param_id}]")
@pytest.mark.parametrize("bench_scope", ["management", "physical"], indirect=True)
def test_discard_then_revert_a_dns_destination(router, webui, client, receiver):
    hostname = router.dns_name
    primary = router.endpoint_addresses["A"]
    alternative = router.endpoint_addresses["B"]

    with step(
        "1. Preview the alternative DNS address and discard the draft",
        expected="The editor returns to the original address and every observation during the edit still identifies it.",
    ):
        webui.dns.open()
        assert router.neutral_settings_digest() == router.reference["settings_sha256"]
        initial = router.observer.read_status()
        assert initial["state"] == "idle"
        assert not webui.is_trial_visible()
        assert not webui.is_draft_visible()
        assert webui.dns.read_edited_address(hostname) == primary
        webui.observer.capture_full_page("1.1", "Original published and editable service address")
        with client.sample_dns_traffic() as samples:
            samples.append(client.observe_dns_traffic())
            webui.dns.set_record_address(hostname, alternative)
            webui.observer.capture_full_page("1.2", "Alternative address entered while the original is published")
            assert webui.dns.read_edited_address(hostname) == alternative
            assert webui.is_draft_visible()
            expect(webui.dns.get_published_address_cell(hostname)).to_have_text(primary)
            samples.append(client.observe_dns_traffic())

            response = webui.click_discard_changes()
            assert response["http_status"] == 200
            assert response["body"].get("ok") is True
            webui.wait_for_refresh()
            expect(webui.dns.get_edited_address_field(hostname)).to_have_value(primary)
            webui.observer.capture_full_page("1.3", "Original DNS address restored in the editor after discard")
            samples.append(client.observe_dns_traffic())

        assert not webui.is_draft_visible()
        assert not webui.is_trial_visible()
        assert webui.dns.read_published_address(hostname) == primary
        attach_observation("DNS and client samples spanning the edit and discard", samples)
        assert len(samples) >= 4
        for sample in samples:
            assert "error" not in sample, sample
            assert sample["dns_address"] == primary
            if router.physical:
                request = sample["client"]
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
                assert receipt is not None, "Primary destination did not record the request"
                assert receipt["label"] == "A"
                assert receipt["source"] in router.wan_addresses

        after_discard = router.observer.read_status()
        timeline = [s for s in router.observer.samples if initial["when"] <= s["when"] <= after_discard["when"]]
        for sample in timeline:
            assert sample.get("state") == "idle", sample
            assert sample["transaction_id"] == initial["transaction_id"]
        assert max(s["boot_low"] for s in timeline) <= min(s["boot_high"] for s in timeline) + 2

    with step(
        "2. Save the alternative destination and reconnect during its trial",
        expected="The router reboots into a timed trial and publishes the alternative service address.",
    ):
        webui.observer.capture_full_page("2.1", "Original service before starting a trial")
        webui.dns.set_record_address(hostname, alternative)
        webui.observer.capture_full_page("2.2", "Alternative address entered before saving")
        submitted = time.monotonic()
        response = webui.click_save_and_reboot()
        assert response["http_status"] == 200
        assert response["body"].get("ok") is True
        assert response["body"].get("state") == "queued"
        trial = router.observer.wait_for_reboot(after_discard, submitted)
        assert trial["boot"] > after_discard["boot"] + 5
        assert trial["state"] == "awaiting_confirmation"
        assert trial["confirm_remaining"] > 0
        webui.sign_in()
        webui.dns.open()
        webui.observer.capture_full_page("2.3", "Alternative service published during the trial")
        assert webui.is_trial_visible()
        assert webui.dns.read_edited_address(hostname) == alternative
        assert webui.dns.read_published_address(hostname) == alternative
        assert router.observer.read_dns_address(hostname) == alternative
        if router.physical:
            request = client.send_dns_service_request(after_reboot=True)
            peer = router.config["peer"]
            assert request.get("transport_error") is None
            assert request.get("bssid") == peer["bssid"].lower()
            assert request.get("dns_interface") == peer["interface"]
            assert request.get("https_interface") == peer["interface"]
            assert request.get("gateway") == peer["dns"]
            assert request.get("answers") == [alternative]
            assert request.get("http_status") == 200
            assert request.get("label") == "B"
            assert request.get("nonce") == request["request_nonce"]
            receipt = receiver.observer.read_receipt(request["request_nonce"])
            assert receipt is not None, "No receiver recorded the client request"
            assert receipt["label"] == "B"
            assert receipt["source"] in router.wan_addresses

    with step(
        "3. Revert the trial and sign in again to the original service",
        expected="The router restarts before the trial deadline and publishes the original address with no pending decision.",
    ):
        webui.observer.capture_full_page("3.1", "Active alternative address before choosing Revert")
        webui.overview.open()
        webui.observer.capture_full_page("3.2", "Active trial awaiting the administrator decision")
        submitted = time.monotonic()
        response = webui.click_revert()
        assert response["posted"] == str(trial["transaction_id"])
        if response["http_status"] is None:
            assert response["network_error"], "Reboot interrupted the response without a recorded network event"
        else:
            assert response["http_status"] == 200
            assert response["body"].get("ok") is True
            assert response["body"].get("state") == "reverting"
        recovered = router.observer.wait_for_reboot(trial, submitted)
        assert recovered["state"] == "idle"
        assert recovered["boot"] > trial["boot"] + 5
        assert recovered["boot_high"] < trial["when"] + trial["confirm_remaining"]
        webui.sign_in()
        webui.dns.open()
        webui.observer.capture_full_page("3.3", "Original destination published after explicit revert")
        assert not webui.is_draft_visible()
        assert not webui.is_trial_visible()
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

    if webui.observer.reference_dir:
        with allure.step("Compare the captured pages with the reviewed reference images"):
            for checkpoint, image in webui.observer.comparisons.items():
                assert image.reference_size is not None, f"Missing reference for {checkpoint}"
                assert image.actual_size == image.reference_size, f"Page dimensions changed at {checkpoint}"
                assert image.changed_pixels == 0, f"Inspect the pixel difference at {checkpoint}"
