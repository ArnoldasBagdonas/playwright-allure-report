import ipaddress
import time

import allure

from scripts.harness.bench import step, journey_story, attach_observation


@journey_story(__file__)
@allure.title("Route an Ethernet LAN client through a Wi-Fi WAN")
def test_ethernet_lan_routes_through_wifi(isolated_lan, router, webui, client, receiver):
    wired = isolated_lan
    upstream = router.observer.read_interfaces()["client"]
    assert upstream["connected"]
    assert upstream["role"] == "wan"
    assert upstream["address"]

    with step(
        "1. Configure Ethernet LAN, DHCP and forwarding through Wi-Fi WAN",
        expected="Ethernet serves the isolated LAN while Wi-Fi remains the WAN.",
    ):
        webui.ethernet.open()
        webui.observer.capture_full_page("1.1", "Ethernet settings before configuring the isolated LAN")
        webui.ethernet.enable_lan()
        webui.ethernet.set_lan_address(wired["lan_address"], wired["netmask"])
        webui.ethernet.enable_dhcp(wired["pool_start"], wired["pool_end"])
        webui.observer.capture_full_page("1.2", "LAN role and DHCP pool entered before applying")
        webui.routing.open()
        webui.routing.enable_routing()
        webui.firewall.open()
        webui.firewall.enable_lan_to_wan()
        webui.firewall.enable_wifi_nat()
        webui.observer.capture_full_page("1.3", "Forwarding and wireless NAT ready to apply")
        previous = router.observer.read_status()
        submitted = time.monotonic()
        response = webui.click_save_and_reboot()
        assert response["body"].get("state") == "queued"
        # The same Ethernet port now serves LAN at a different IP.
        lan_management = {**router.config, **wired["management"], "management_ip": wired["lan_address"],
                          **wired.get("lan_management", {})}
        router.switch_management(lan_management)
        trial = router.observer.wait_for_reboot(previous, submitted)
        assert trial["state"] == "awaiting_confirmation"
        webui.sign_in()
        webui.ethernet.open()
        webui.observer.capture_full_page("1.4", "Ethernet LAN active during the settings trial")
        links = router.observer.read_interfaces()
        assert links["ethernet"]["role"] == "lan"
        assert links["ethernet"]["address"] == router.management.ip
        assert links["client"]["role"] == "wan"
        assert links["client"]["address"] == upstream["address"]

    with step(
        "2. Renew the wired client lease and inspect its address, gateway and DNS",
        expected="The wired client receives its configured address range, gateway and DNS.",
    ):
        webui.observer.capture_full_page("2.1", "Configured Ethernet LAN before opening the lease view")
        webui.dhcp.open()
        webui.observer.capture_full_page("2.2", "DHCP table before renewing the client lease")
        client.renew_dhcp_lease()
        lease = client.observer.read_lease()
        webui.wait_for_refresh()
        webui.observer.capture_full_page("2.3", "DHCP view after the client lease renewal")
        attach_observation("Lease read on the isolated wired client", lease)
        assert lease["interface"] == router.rig["wired_receiver"]["interface"]
        assert lease["gateway"] == wired["lan_address"]
        assert wired["dns"] in lease["dns"]
        assert ipaddress.IPv4Address(wired["pool_start"]) <= ipaddress.IPv4Address(lease["address"])
        assert ipaddress.IPv4Address(lease["address"]) <= ipaddress.IPv4Address(wired["pool_end"])

    with step(
        "3. Send a numbered HTTPS request and observe its translated source at the receiver",
        expected="The receiver sees the request ID and the Wi-Fi WAN source.",
    ):
        webui.observer.capture_full_page("3.1", "DHCP view before tracing the routed request")
        webui.overview.open()
        webui.observer.capture_full_page("3.2", "Active WAN and LAN before the HTTPS request")
        sample = client.send_https_request()
        webui.wait_for_refresh()
        webui.observer.capture_full_page("3.3", "Interfaces after the receiver replied")
        attach_observation("Request from the DHCP client and translated receiver receipt", sample)
        assert "error" not in sample
        assert sample["client_ip"] == lease["address"]
        assert sample["http_status"] == 200
        sample_receipt = receiver.observer.read_receipt(sample["request_id"])
        assert sample_receipt is not None, f"Missing receiver receipt for {sample['request_id']}"
        assert sample_receipt["id"] == sample["request_id"]
        assert sample_receipt["source"] == router.observer.read_interfaces()["client"]["address"]

    with step(
        "4. Keep the settings and open a fresh client connection",
        expected="A new connection still reaches the receiver through Wi-Fi.",
    ):
        webui.observer.capture_full_page("4.1", "Wired settings before the decision")
        webui.overview.open()
        webui.observer.capture_full_page("4.2", "Trial ready to confirm after successful NAT traffic")
        response = webui.click_keep_these_settings()
        webui.wait_for_refresh()
        webui.observer.capture_full_page("4.3", "Confirmed LAN configuration")
        assert response["body"].get("state") == "confirmed"
        assert response["body"].get("storage") == "eeprom"
        assert not webui.is_trial_visible()
        fresh = client.send_https_request()
        attach_observation("Fresh connection after confirmation", fresh)
        assert "error" not in fresh
        assert fresh["http_status"] == 200
        fresh_receipt = receiver.observer.read_receipt(fresh["request_id"])
        assert fresh_receipt is not None, f"Missing receiver receipt for {fresh['request_id']}"
        assert fresh_receipt["connection"] != sample_receipt["connection"]
        assert fresh_receipt["id"] == fresh["request_id"]
        assert fresh_receipt["source"] == router.observer.read_interfaces()["client"]["address"]

    if webui.observer.reference_dir:
        with allure.step("Compare the captured pages with the reviewed reference images"):
            for checkpoint, image in webui.observer.comparisons.items():
                assert image.reference_size is not None, f"Missing reference for {checkpoint}"
                assert image.actual_size == image.reference_size, f"Page dimensions changed at {checkpoint}"
                assert image.changed_pixels == 0, f"Inspect the pixel difference at {checkpoint}"
