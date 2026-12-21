import allure
import pytest
from playwright.sync_api import expect

from scripts.harness.bench import attach_observation, journey_story, step
from scripts.harness.preflight import observe_hotspot


@pytest.mark.usefixtures("bench_dns_endpoints", "confirmed_dns_record")
@journey_story(__file__)
@allure.title("Sign in to the commissioned router and trace a request to the published service [{param_id}]")
@pytest.mark.parametrize("bench_scope", ["management", "physical"], indirect=True)
def test_commissioned_service_path(router, webui, client, receiver):
    check_hotspot = not router.config.get("management_only")
    if not router.physical:
        allure.dynamic.title("Sign in to the commissioned router and check the management service path")
    hostname = router.dns_name
    primary = router.endpoint_addresses["A"]

    with step(
        "1. Identify the router and its management and wireless links",
        expected="The router matches the commissioned release and the required management and wireless links are reachable.",
    ):
        webui.overview.open()
        webui.observer.capture_full_page("1.1", "Management overview after sign-in")
        assert webui.login_heading == "Overview"
        assert webui.connection_label == "Connected"
        webui.diagnostics.open()
        webui.observer.capture_full_page("1.2", "Router diagnostics before reading the release")
        firmware = router.management.read_response("/api/firmware/status")
        assert firmware["http_status"] == 200
        assert firmware["body"]["state"] == "idle"
        assert firmware["body"]["version"] == router.reference["firmware_version"]
        assert firmware["body"]["active_bank"] == router.reference["active_bank"]
        assert router.partition_sha256["linux"] == router.reference["partition_sha256"]["linux"]
        assert router.partition_sha256["rootfs"] == router.reference["partition_sha256"]["rootfs"]

        webui.overview.open()
        webui.observer.capture_full_page("1.3", "Overview with the current interface addresses")
        interfaces = router.observer.read_interfaces()
        link = interfaces[router.config["management_link"]]
        assert link["connected"]
        assert link["address"] == router.management.ip
        if check_hotspot:
            for interface in ("ap", "client"):
                assert interfaces[interface]["connected"], f"{interface} is disconnected"
                assert interfaces[interface]["address"], f"{interface} has no address"
            hotspot = observe_hotspot(router.config["hotspot_interface"], interfaces["client"]["address"])
            attach_observation("Wireless WAN station and host neighbor observations", hotspot)
            if expected_ssid := router.config.get("hotspot_ssid"):
                actual_ssid = router.observer.read_settings()["CLIENT_SSID"]
                attach_observation("Configured wireless uplink SSID", {"expected": expected_ssid, "actual": actual_ssid})
                assert actual_ssid == expected_ssid
                assert hotspot["ssid"] == expected_ssid
            assert hotspot["gateway"] is None
            assert set(hotspot["neighbor_macs"]).intersection(hotspot["station_macs"]), "WAN neighbor absent from hotspot"

    with step(
        "2. Read the published service address and check the controlled HTTPS destinations",
        expected="Each selected listener echoes its request. The router publishes the primary address for the client.",
    ):
        webui.observer.capture_full_page("2.1", "Connected router before opening DNS")
        webui.dns.open()
        webui.observer.capture_full_page("2.2", "Confirmed service record before requesting it")
        assert router.neutral_settings_digest() == router.reference["settings_sha256"]
        assert router.observer.read_status()["state"] == "idle"
        assert not webui.is_draft_visible()
        assert not webui.is_trial_visible()
        assert webui.dns.read_edited_address(hostname) == primary
        expect(webui.dns.get_published_address_cell(hostname)).to_have_text(primary)
        assert router.observer.read_dns_address(hostname) == primary
        attach_observation("Host HTTPS listener checks", router.endpoints.self_checks)
        for label, check in router.endpoints.self_checks.items():
            assert check.get("bind_error") is None, f"Could not bind endpoint {label}"
            assert check["exit_code"] == 0, f"HTTPS self-check failed for {label}"
            assert check["response"]["label"] == label
            assert check["response"]["nonce"] == check["request_nonce"]

        webui.wait_for_refresh()
        webui.observer.capture_full_page("2.3", "Published service after refreshing the DNS table")
        if router.physical:
            request = client.send_dns_service_request()
            peer = router.config["peer"]
            assert peer["dns"] == interfaces["ap"]["address"]
            assert request.get("transport_error") is None
            assert request.get("bssid") == peer["bssid"].lower()
            if "ssid" in peer:
                assert request.get("ssid") == peer["ssid"]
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
