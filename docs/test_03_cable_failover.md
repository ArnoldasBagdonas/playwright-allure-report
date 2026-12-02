# Fail over to Wi-Fi when Ethernet is unplugged, then return to Ethernet

## Set up

Connect a physical client to the EDGE Router’s Wi-Fi access point. Establish Ethernet as preferred WAN, Wi-Fi as standby, and a single receiver reachable through both. The test host must still reach the client controller and cable actuator when the EDGE Router’s Ethernet link is down.

## Test body

1. Establish traffic through Ethernet and record the last wired receipt.
   **Expected.** The independent receiver observes the Ethernet WAN as the source. A second stream establishes a reusable TLS connection.

2. Disconnect the Ethernet cable and observe delivery over Wi-Fi.
   **Expected.** The actuator reports link down. The receiver gets a fresh authenticated request through the Wi-Fi WAN within the observation window.

3. Reconnect the cable and measure the return to Ethernet.
   **Expected.** After link up, the same receiver sees the Ethernet source again. Record each delivery gap and whether the long-lived connection had to reopen.

## Tear down

Reconnect the cable even on failure. Preserve timestamped receipts and errors, then verify management recovery and configuration restoration.
