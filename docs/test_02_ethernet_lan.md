# Route an Ethernet LAN client through a Wi-Fi WAN

## Set up

Isolate the EDGE Router’s Ethernet segment from the office network. Prepare Ethernet administration on both the initial WAN address and the target LAN subnet, an independent recovery route, a DHCP client on the isolated segment, the Wi-Fi upstream and a controlled HTTPS receiver.

## Test body

1. Configure Ethernet LAN, DHCP and forwarding through Wi-Fi WAN.
   **Expected.** The single physical port changes to LAN on the isolated segment. The Wi-Fi WAN retains its upstream role during the trial.

2. Renew the wired client lease and inspect its address, gateway and DNS.
   **Expected.** The client gets an address within the configured lease pool on its wired interface, with the expected gateway and DNS server.

3. Send a numbered HTTPS request and observe its translated source at the receiver.
   **Expected.** The receiver echoes the unique request ID and observes the router’s Wi-Fi WAN address as the source.

4. Keep the settings and open a fresh client connection.
   **Expected.** The router confirms persistence. A new HTTPS connection from the wired client succeeds with the same translated source.

## Tear down

Restore the previous Ethernet role while still isolated. Verify the commissioned configuration before reconnecting the office cable.
