# When an administrator confirms a DNS change, the next administrator sees the new address after reboot

## Set up

Start on the EDGE Router with the commissioned configuration and a confirmed temporary manual DNS record at the original address. The bench profile supplies the intended new address independently of the Web UI. Both administrators use the configured lab account in separate browser contexts.

## Test body

1. Move the service and read the published DNS record during its trial.
   **Expected.** The current DNS table keeps the old address during editing and publishes the new address after Save and reboot. In physical scope, the AP client resolves this address and the new HTTPS destination records its request.

2. Keep the new settings and restart the router independently.
   **Expected.** The router acknowledges confirmation in persistent storage. The independent USB restart returns the configuration to idle.

3. Sign in as the next administrator and read the published service address.
   **Expected.** The published row for the service must show the intended new address. Capture the page, the DNS row and the expected and observed values before making the assertion. In physical scope, the AP client repeats the request after reboot and the new destination records its request ID and router WAN source.

## Tear down

Remove the temporary record and verify the commissioned public configuration fingerprint and Ethernet management access, including after a failing assertion.
