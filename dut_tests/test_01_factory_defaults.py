import time

import allure

from scripts.harness.bench import step, journey_story


@journey_story(__file__)
@allure.title("Restore factory defaults after saving a custom configuration")
def test_restore_factory_defaults(factory_release, router, webui, client, receiver):
    hostname = router.dns_name
    address = router.endpoint_addresses["A"]
    factory = factory_release

    with step(
        "1. Add a custom DNS record and try it after Save and reboot",
        expected="The new DNS address is published during the trial.",
    ):
        webui.diagnostics.open()
        device_id = webui.diagnostics.read_device_id()
        assert device_id
        assert device_id == router.commissioned_device_id
        webui.dns.open()
        webui.observer.capture_full_page("1.1", "DNS before entering the custom record")
        assert webui.dns.read_edited_address(hostname) is None
        webui.dns.click_add_entry()
        webui.dns.set_new_hostname(hostname)
        webui.dns.set_record_address(hostname, address)
        webui.observer.capture_full_page("1.2", "Custom hostname and address ready to save")
        assert webui.dns.read_edited_address(hostname) == address
        previous = router.observer.read_status()
        submitted = time.monotonic()
        response = webui.click_save_and_reboot()
        assert response["body"].get("state") == "queued"
        webui.observer.capture_full_page("1.3", "Save acknowledgement before restart", transient=True)
        trial = router.observer.wait_for_reboot(previous, submitted)
        assert trial["state"] == "awaiting_confirmation"
        webui.sign_in()
        webui.dns.open()
        webui.observer.capture_full_page("1.4", "Published custom record in the new trial")
        assert webui.dns.read_published_address(hostname) == address

    with step(
        "2. Use the service before keeping the settings",
        expected="The client reaches the service and the router confirms the settings.",
    ):
        webui.observer.capture_full_page("2.1", "DNS record before the client request")
        response = client.send_dns_service_request()
        assert response.get("answers") == [address]
        assert response.get("http_status") == 200
        receipt = receiver.observer.read_receipt(response["request_nonce"])
        assert receipt is not None, "No request arrived at either DNS destination"
        assert receipt["label"] == "A"
        assert response.get("nonce") == response["request_nonce"]
        assert receipt["source"] in router.wan_addresses
        webui.overview.open()
        webui.observer.capture_full_page("2.2", "Keep these settings available after the client request")
        response = webui.click_keep_these_settings()
        webui.wait_for_refresh()
        webui.observer.capture_full_page("2.3", "Settings confirmed")
        assert response["body"].get("state") == "confirmed"
        assert response["body"].get("storage") == "eeprom"
        assert not webui.is_trial_visible()

    with step(
        "3. Restart independently and use the saved service again",
        expected="The saved record still works after a USB restart.",
    ):
        webui.observer.capture_full_page("3.1", "Confirmed configuration before inspecting DNS")
        webui.dns.open()
        webui.observer.capture_full_page("3.2", "Saved DNS record before USB restart")
        previous = router.observer.read_status()
        started = time.monotonic()
        router.reboot()
        restarted = router.observer.wait_for_reboot(previous, started)
        assert restarted["state"] == "idle"
        webui.sign_in()
        webui.dns.open()
        webui.observer.capture_full_page("3.3", "Custom record after independent restart")
        assert webui.dns.read_published_address(hostname) == address
        response = client.send_dns_service_request()
        assert response.get("http_status") == 200
        assert response.get("nonce") == response["request_nonce"]
        receipt = receiver.observer.read_receipt(response["request_nonce"])
        assert receipt is not None, "No request arrived at either DNS destination"
        assert receipt["label"] == "A"

    with step(
        "4. Preview factory defaults while the saved service still works",
        expected="The reset draft removes the record in the editor while the running service remains reachable.",
    ):
        webui.observer.capture_full_page("4.1", "Custom record before the reset preview")
        webui.administration.open()
        webui.observer.capture_full_page("4.2", "Restore factory settings before loading defaults")
        assert webui.administration.click_restore_factory_settings() == 200
        webui.dns.open()
        webui.observer.capture_full_page("4.3", "Draft defaults and the still-published custom record")
        assert webui.is_draft_visible()
        assert webui.dns.read_edited_address(hostname) is None
        assert webui.dns.read_published_address(hostname) == address
        response = client.send_dns_service_request()
        assert response.get("http_status") == 200
        assert response.get("nonce") == response["request_nonce"]
        receipt = receiver.observer.read_receipt(response["request_nonce"])
        assert receipt is not None, "No request arrived at either DNS destination"
        assert receipt["label"] == "A"

    with step(
        "5. Apply factory defaults and reconnect through the factory interface",
        expected="Factory network settings take effect and the device keeps its identity.",
    ):
        webui.observer.capture_full_page("5.1", "Defaults pending before reviewing the factory network")
        webui.wifi.open()
        webui.observer.capture_full_page("5.2", "Factory access-point address before applying")
        assert webui.wifi.read_ap_address() == factory["defaults"]["AP_ADDRESS"]
        previous = router.observer.read_status()
        submitted = time.monotonic()
        response = webui.click_save_and_reboot()
        assert response["body"].get("state") == "queued"
        router.switch_management(dict(router.config, **factory["management"]))
        trial = router.observer.wait_for_reboot(previous, submitted)
        assert trial["state"] == "awaiting_confirmation"
        webui.sign_in()
        webui.dns.open()
        webui.observer.capture_full_page("5.3", "Factory configuration active after reconnect")
        assert webui.dns.read_published_address(hostname) is None
        settings = router.observer.read_settings()
        for field, expected in factory["defaults"].items():
            assert settings[field] == expected, f"Factory default for {field}"
        webui.diagnostics.open()
        assert webui.diagnostics.read_device_id() == device_id
        positive = client.resolve_name(factory["positive_name"], peer=factory["peer"])
        assert positive["answers"] == [factory["positive_address"]]
        removed = client.resolve_name(hostname, peer=factory["peer"])
        assert removed["rcode"] in {"NOERROR", "NXDOMAIN"}
        assert removed["answers"] == []

    with step(
        "6. Keep the factory settings and prove they survive a restart",
        expected="A fresh sign-in shows the same factory defaults after reboot.",
    ):
        webui.observer.capture_full_page("6.1", "Device identity before confirming the defaults")
        webui.overview.open()
        webui.observer.capture_full_page("6.2", "Factory settings ready to confirm")
        response = webui.click_keep_these_settings()
        webui.wait_for_refresh()
        webui.observer.capture_full_page("6.3", "Factory settings saved")
        assert response["body"].get("storage") == "eeprom"
        previous = router.observer.read_status()
        started = time.monotonic()
        router.reboot()
        restarted = router.observer.wait_for_reboot(previous, started)
        assert restarted["state"] == "idle"
        webui.sign_in()
        webui.dns.open()
        webui.observer.capture_full_page("6.4", "Factory DNS configuration after independent restart")
        assert webui.dns.read_published_address(hostname) is None
        assert not webui.is_trial_visible()
        settings = router.observer.read_settings()
        for field, expected in factory["defaults"].items():
            assert settings[field] == expected, f"Persisted factory default for {field}"
        webui.diagnostics.open()
        assert webui.diagnostics.read_device_id() == device_id

    if webui.observer.reference_dir:
        with allure.step("Compare the captured pages with the reviewed reference images"):
            for checkpoint, image in webui.observer.comparisons.items():
                assert image.reference_size is not None, f"Missing reference for {checkpoint}"
                assert image.actual_size == image.reference_size, f"Page dimensions changed at {checkpoint}"
                assert image.changed_pixels == 0, f"Inspect the pixel difference at {checkpoint}"
