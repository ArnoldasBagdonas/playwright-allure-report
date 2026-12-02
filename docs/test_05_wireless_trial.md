# Try the wireless path and revert the settings change

## Set up

Start with both EDGE Router uplinks available and Ethernet preferred. A physical client on the AP uses one fixed upstream receiver. The source observed there identifies which router uplink carried the request before the two paths share an upstream NAT. The wired management variant follows the same UI trial and observes the applied priorities. The physical variant adds receiver evidence of actual forwarding.

## Test body

1. Read the initial uplink preference.
   **Expected.** Ethernet has the preferred metric. In physical scope, the receiver sees the router’s Ethernet WAN address and returns the request ID.

2. Prefer Wi-Fi and save the trial settings.
   **Expected.** The trial boot presents the proposed wireless priority and the confirmation controls.

3. Inspect the active wireless preference while Ethernet remains available.
   **Expected.** Ethernet remains linked and the running settings prefer wireless. In physical scope, a fresh request to the same receiver arrives from the Wi-Fi WAN address.

4. Revert the trial before its deadline and use Ethernet again.
   **Expected.** The device restarts before trial expiry. A fresh sign-in shows the original priorities and, in physical scope, a new request arrives from Ethernet.

## Tear down

Recover any owned trial, verify the starting priorities and record a final wired receipt.
