from contextlib import closing
import time

import allure

from scripts.harness.bench import step, journey_story, attach_observation, run_equipment


@journey_story(__file__)
@allure.title("Fail over to Wi-Fi when Ethernet is unplugged, then return to Ethernet")
def test_cable_failover_and_return(controlled_cable, router, webui, client, receiver):
    cable = controlled_cable
    window = cable.get("observation_seconds", 90)
    links = router.observer.read_interfaces()
    ethernet = links["ethernet"]["address"]
    wireless = links["client"]["address"]

    with (closing(client.open_session()) as session_client,
          session_client.sampling("persistent") as session_samples,
          client.sample_https_requests("fresh") as samples):
        with step(
            "1. Establish traffic through Ethernet and record the last wired receipt",
            expected="Fresh and persistent HTTPS requests initially reach the receiver through Ethernet.",
        ):
            webui.overview.open()
            webui.observer.capture_full_page("1.1", "Both WAN interfaces before the cable test")
            webui.routing.open()
            webui.observer.capture_full_page("1.2", "Ethernet preferred before disconnecting")
            baseline = receiver.observer.wait_for_source(samples, ethernet, 0, window)
            assert baseline
            assert baseline[-1].get("http_status") == 200
            assert baseline[-1]["receipt"]["source"] == ethernet
            assert baseline[-1]["receipt"]["id"] == baseline[-1]["request_id"]
            persistent = receiver.observer.wait_for_source(session_samples, ethernet, 0, window)
            assert persistent
            assert persistent[-1].get("http_status") == 200
            original_connection = persistent[-1]["receipt"]["connection"]
            webui.observer.capture_full_page("1.3", "Active routing configuration with wired delivery")

        with step(
            "2. Disconnect the Ethernet cable and observe delivery over Wi-Fi",
            expected="The independent observer sees link loss and the receiver sees a new request arrive over Wi-Fi.",
        ):
            webui.observer.capture_full_page("2.1", "Confirmed wired preference before the cable event")
            webui.overview.open()
            webui.observer.capture_full_page("2.2", "Ethernet link immediately before disconnection")
            removed = time.monotonic()
            run_equipment(cable["disconnect"])
            # Control and observation remain reachable while Ethernet is unplugged.
            assert run_equipment(cable["link_state"]).strip() == "down"
            after_removal = receiver.observer.wait_for_source(samples, wireless, removed, window)
            wireless_samples = [s for s in after_removal if s.get("receipt", {}).get("source") == wireless]
            assert wireless_samples, "No reading delivered through the wireless WAN after cable removal"
            first_wireless = wireless_samples[0]
            assert first_wireless["receipt"]["id"] == first_wireless["request_id"]
            assert first_wireless["http_status"] == 200
            webui.wait_for_refresh()
            webui.observer.capture_full_page("2.3", "Overview from the independent management path during cable loss")

        with step(
            "3. Reconnect the cable and measure the return to Ethernet",
            expected="After Ethernet returns, the receiver sees its source address again.",
        ):
            webui.observer.capture_full_page("3.1", "Wireless delivery before restoring the cable")
            webui.routing.open()
            webui.observer.capture_full_page("3.2", "Active routes immediately before reconnection")
            inserted = time.monotonic()
            run_equipment(cable["reconnect"])
            assert run_equipment(cable["link_state"]).strip() == "up"
            after_return = receiver.observer.wait_for_source(samples, ethernet, inserted, window)
            wired_samples = [s for s in after_return if s.get("receipt", {}).get("source") == ethernet]
            assert wired_samples, "No wired delivery after reconnecting the cable"
            first_wired = wired_samples[0]
            assert first_wired["receipt"]["id"] == first_wired["request_id"]
            assert first_wired["http_status"] == 200
            webui.overview.open()
            webui.observer.capture_full_page("3.3", "Overview after Ethernet delivery resumed")
            # Obtain a post-recovery response on the independent long-lived stream.
            deadline = time.monotonic() + window
            while time.monotonic() < deadline and not any(
                    s["observed_at"] >= first_wired["observed_at"] and "receipt" in s for s in session_samples):
                time.sleep(0.25)
    last_wired = max(s["observed_at"] for s in samples if s.get("receipt", {}).get("source") == ethernet
                     and s["observed_at"] < first_wireless["observed_at"])
    last_wireless = max(s["observed_at"] for s in samples if s.get("receipt", {}).get("source") == wireless
                        and s["observed_at"] < first_wired["observed_at"])
    attach_observation("Cable events and delivery gaps", {
        "removal_to_wifi_seconds": first_wireless["observed_at"] - removed,
        "return_to_ethernet_seconds": first_wired["observed_at"] - inserted,
        "first_delivery_gap_seconds": first_wireless["observed_at"] - last_wired,
        "return_delivery_gap_seconds": first_wired["observed_at"] - last_wireless,
        "unsuccessful_requests": sum("receipt" not in s for s in samples),
        "original_connection_id": original_connection,
        "final_connection_id": next((s["receipt"]["connection"] for s in reversed(session_samples)
                                     if s["observed_at"] >= first_wired["observed_at"] and "receipt" in s), None),
        "reopened_connections": sorted({s["receipt"]["connection"] for s in session_samples
                                        if "receipt" in s} - {original_connection}),
        "persistent_errors": [s["error"] for s in session_samples if "error" in s]})

    if webui.observer.reference_dir:
        with allure.step("Compare the captured pages with the reviewed reference images"):
            for checkpoint, image in webui.observer.comparisons.items():
                assert image.reference_size is not None, f"Missing reference for {checkpoint}"
                assert image.actual_size == image.reference_size, f"Page dimensions changed at {checkpoint}"
                assert image.changed_pixels == 0, f"Inspect the pixel difference at {checkpoint}"
