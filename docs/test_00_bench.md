# Sign in to the commissioned router and check the service path

## Set up

Open a fresh management session on the selected EDGE Router. Measure the installed partitions, start the primary HTTPS destination on an Ethernet-only bench or both destinations with a hotspot and prepare the temporary service name at its confirmed primary address. Physical scope also requires a client connected to the router access point.

## Test body

1. Identify the router and its management and wireless links.
   **Expected.** The administrator sees a connected overview. The active bank, release and both partition hashes match the bench reference. The management address is on the selected interface and the host hotspot, when configured, lists the router’s wireless WAN station.

2. Read the published service address and check the controlled HTTPS destinations.
   **Expected.** The editor and running DNS table show the primary address with no pending decision. Each selected HTTPS destination echoes the ID sent to it. In physical scope, a request through the router AP resolves to the primary destination and its receiver records the same request from a router WAN address.

## Tear down

Remove the reserved DNS record, check the commissioned configuration and management access, and close the listeners, independent observer and browser.
