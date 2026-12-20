from contextlib import nullcontext
import time

import allure
import pytest


from scripts.harness.bench import step, journey_story


@pytest.mark.usefixtures("ap_traffic", "ethernet_preferred")
@journey_story(__file__)
@allure.title("Unsaved routing changes leave active connections uninterrupted [{param_id}]")
@pytest.mark.parametrize("bench_scope", ["management", "physical"], indirect=True)
def test_unsaved_routing_priorities(router, webui, client, receiver):
    if not router.physical:
        allure.dynamic.title("Discard unsaved routing priorities and observe uninterrupted router uptime [management]")
    webui.routing.open()
    ethernet = webui.routing.read_ethernet_metric()
    wireless = webui.routing.read_wifi_metric()
    baseline = router.observer.read_status()
    assert baseline["state"] == "idle"
    assert int(ethernet) < int(wireless)
    if router.physical:
        first = client.send_https_request("persistent")
        assert "error" not in first
        assert first["http_status"] == 200
        first_receipt = receiver.observer.read_receipt(first["request_id"])
        assert first_receipt is not None, f"Missing receiver receipt for {first['request_id']}"
        assert first_receipt["id"] == first["request_id"]
        assert first_receipt["source"] == router.observer.read_interfaces()["ethernet"]["address"]

    stream = client.sample_https_requests("persistent") if router.physical else nullcontext([])
    with stream as readings:
        with step(
            "1. Edit the uplink priorities and leave the draft open",
            expected="The editor prefers Wi-Fi while the running priorities still prefer Ethernet.",
        ):
            webui.observer.capture_full_page("1.1", "Confirmed uplink priorities")
            webui.routing.set_ethernet_metric(wireless)
            webui.routing.set_wifi_metric(ethernet)
            webui.observer.capture_full_page("1.2", "Wi-Fi preferred in the editor")
            assert webui.is_draft_visible()
            assert webui.routing.read_wifi_metric() == ethernet
            draft_open = time.monotonic()
            time.sleep(3)  # Observe multiple independent samples during the draft.
            active = router.observer.read_settings()
            assert active["ETH_METRIC"] == ethernet
            assert active["WIFI_METRIC"] == wireless
            webui.observer.capture_full_page("1.3", "Draft remains pending while the original priorities are active")

        with step(
            "2. Discard the edit and read the restored priorities",
            expected="Both priorities return to their saved values and the trial and draft controls disappear.",
        ):
            webui.observer.capture_full_page("2.1", "Routing page with a pending edit")
            webui.overview.open()
            webui.observer.capture_full_page("2.2", "Global Discard changes button before the decision")
            response = webui.click_discard_changes()
            assert response["http_status"] == 200
            assert response["body"].get("ok") is True
            webui.routing.open()
            assert webui.routing.read_ethernet_metric() == ethernet
            webui.observer.capture_full_page("2.3", "Restored priorities after discard")
            assert webui.routing.read_wifi_metric() == wireless
            assert not webui.is_draft_visible()
            assert not webui.is_trial_visible()
            discarded_at = time.monotonic()
            final = router.observer.read_status()

    with step(
        "3. Inspect the connection and router observations spanning the edit and discard",
        expected="Uptime stays continuous. In physical scope, sampled requests use the same Ethernet connection.",
    ):
        webui.observer.capture_full_page("3.1", "Restored routing page before reviewing the running device")
        webui.overview.open()
        webui.observer.capture_full_page("3.2", "Connection status before the final observation")
        statuses = [s for s in router.observer.samples if baseline["when"] <= s["when"] <= final["when"]]
        assert len(statuses) >= 2
        for status in statuses:
            assert status.get("state") == "idle"
            assert status["transaction_id"] == baseline["transaction_id"]
        assert max(s["boot_low"] for s in statuses) <= min(s["boot_high"] for s in statuses) + 2
        if router.physical:
            assert any(draft_open < s["observed_at"] < discarded_at for s in readings)
            after = client.send_https_request("persistent")
            for sample in [*readings, after]:
                assert "error" not in sample
                assert sample["http_status"] == 200
                sample_receipt = receiver.observer.read_receipt(sample["request_id"])
                assert sample_receipt is not None, f"Missing receiver receipt for {sample['request_id']}"
                assert sample_receipt["id"] == sample["request_id"]
                assert sample_receipt["source"] == first_receipt["source"]
                assert sample_receipt["connection"] == first_receipt["connection"]

        webui.wait_for_refresh()
        webui.observer.capture_full_page("3.3", "Connected router with no pending settings decision")

    if webui.observer.reference_dir:
        with allure.step("Compare the captured pages with the reviewed reference images"):
            for checkpoint, image in webui.observer.comparisons.items():
                assert image.reference_size is not None, f"Missing reference for {checkpoint}"
                assert image.actual_size == image.reference_size, f"Page dimensions changed at {checkpoint}"
                assert image.changed_pixels == 0, f"Inspect the pixel difference at {checkpoint}"
