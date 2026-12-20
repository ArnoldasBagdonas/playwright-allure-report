import time

import allure
import pytest

from scripts.harness.bench import step, journey_story, attach_observation


@pytest.mark.usefixtures("dual_wan_traffic", "ethernet_preferred")
@journey_story(__file__)
@allure.title("Try the wireless path and revert the settings change [{param_id}]")
@pytest.mark.parametrize("bench_scope", ["management", "physical"], indirect=True)
def test_try_wireless_and_revert(router, webui, client, receiver):
    if not router.physical:
        allure.dynamic.title("Apply a wireless priority change and explicitly revert it [management]")
    links = router.observer.read_interfaces()
    ethernet = links["ethernet"]["address"]
    wireless = links["client"]["address"]

    with step(
        "1. Read the initial uplink preference",
        expected="Ethernet is connected and has the preferred metric.",
    ):
        webui.routing.open()
        webui.observer.capture_full_page("1.1", "Uplink priorities before establishing traffic")
        webui.overview.open()
        webui.observer.capture_full_page("1.2", "Ethernet status before reading the active preference")
        before = router.observer.read_settings()
        assert links["ethernet"]["connected"]
        assert int(before["ETH_METRIC"]) < int(before["WIFI_METRIC"])
        if router.physical:
            initial = client.send_https_request()
            attach_observation("Initial Ethernet receipt", initial)
            assert initial.get("http_status") == 200
            initial_receipt = receiver.observer.read_receipt(initial["request_id"])
            assert initial_receipt is not None, f"Missing receiver receipt for {initial['request_id']}"
            assert initial_receipt["id"] == initial["request_id"]
            assert initial_receipt["source"] == ethernet
        webui.wait_for_refresh()
        webui.observer.capture_full_page("1.3", "Router overview with the initial Ethernet preference")

    with step(
        "2. Prefer Wi-Fi and save the trial settings",
        expected="Wi-Fi is preferred during the new settings trial.",
    ):
        webui.routing.open()
        wired_metric = webui.routing.read_ethernet_metric()
        wifi_metric = webui.routing.read_wifi_metric()
        webui.observer.capture_full_page("2.1", "Original uplink priorities")
        webui.routing.set_ethernet_metric(wifi_metric)
        webui.routing.set_wifi_metric(wired_metric)
        webui.observer.capture_full_page("2.2", "Wireless priority entered before saving")
        assert webui.is_draft_visible()
        previous = router.observer.read_status()
        submitted = time.monotonic()
        response = webui.click_save_and_reboot()
        assert response["http_status"] == 200
        assert response["body"].get("ok") is True
        assert response["body"].get("state") == "queued"
        trial = router.observer.wait_for_reboot(previous, submitted)
        assert trial["state"] == "awaiting_confirmation"
        webui.sign_in()
        webui.routing.open()
        webui.observer.capture_full_page("2.3", "Wireless priority active during trial")
        assert webui.is_trial_visible()
        assert webui.routing.read_wifi_metric() == wired_metric

    with step(
        "3. Inspect the active wireless preference while Ethernet remains available",
        expected="Ethernet stays connected. In physical scope, the receiver sees the Wi-Fi WAN source.",
    ):
        webui.observer.capture_full_page("3.1", "Trial priorities before inspecting the WAN links")
        webui.overview.open()
        webui.observer.capture_full_page("3.2", "WAN link status before checking the running priorities")
        assert router.observer.read_interfaces()["ethernet"]["connected"]
        active = router.observer.read_settings()
        assert active["ETH_METRIC"] == wifi_metric
        assert active["WIFI_METRIC"] == wired_metric
        if router.physical:
            reading = client.send_https_request()
            attach_observation("Trial receipt from the wireless WAN", reading)
            assert reading.get("http_status") == 200
            reading_receipt = receiver.observer.read_receipt(reading["request_id"])
            assert reading_receipt is not None, f"Missing receiver receipt for {reading['request_id']}"
            assert reading_receipt["id"] == reading["request_id"]
            assert reading_receipt["source"] == wireless
        webui.wait_for_refresh()
        webui.observer.capture_full_page("3.3", "Ethernet link status during the wireless-priority trial")

    with step(
        "4. Revert the trial before its deadline and use Ethernet again",
        expected="Explicit revert restarts the router before expiry and restores the Ethernet preference.",
    ):
        webui.observer.capture_full_page("4.1", "Active wireless trial before the decision")
        webui.overview.open()
        webui.observer.capture_full_page("4.2", "Revert available while Ethernet is connected")
        clicked = time.monotonic()
        response = webui.click_revert()
        assert response["posted"] == str(trial["transaction_id"])
        if response["http_status"] is not None:
            assert response["http_status"] == 200
            assert response["body"].get("ok") is True
            assert response["body"].get("state") == "reverting"
        else:
            assert response["network_error"]
        idle = router.observer.wait_for_reboot(trial, clicked)
        assert idle["state"] == "idle"
        assert idle["boot"] > trial["boot"] + 5
        assert idle["boot_high"] < trial["when"] + trial["confirm_remaining"]
        webui.sign_in()
        webui.routing.open()
        webui.observer.capture_full_page("4.3", "Original wired priorities after revert")
        assert not webui.is_trial_visible()
        assert not webui.is_draft_visible()
        assert webui.routing.read_ethernet_metric() == wired_metric
        assert webui.routing.read_wifi_metric() == wifi_metric
        if router.physical:
            restored = client.send_https_request()
            attach_observation("Ethernet receipt after revert", restored)
            assert restored.get("http_status") == 200
            restored_receipt = receiver.observer.read_receipt(restored["request_id"])
            assert restored_receipt is not None, f"Missing receiver receipt for {restored['request_id']}"
            assert restored_receipt["id"] == restored["request_id"]
            assert restored_receipt["source"] == ethernet

    if webui.observer.reference_dir:
        with allure.step("Compare the captured pages with the reviewed reference images"):
            for checkpoint, image in webui.observer.comparisons.items():
                assert image.reference_size is not None, f"Missing reference for {checkpoint}"
                assert image.actual_size == image.reference_size, f"Page dimensions changed at {checkpoint}"
                assert image.changed_pixels == 0, f"Inspect the pixel difference at {checkpoint}"
