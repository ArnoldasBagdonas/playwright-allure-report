# Failure demonstration — When an administrator skips confirmation, the persistence check detects the old DNS address

## Set up

Sign in to the EDGE Router over Ethernet. Start with a confirmed manual DNS record at its original address. Take the intended new address from the bench profile. The two administrators use the same lab account in separate browser sessions.

## Test body

1. Edit the service address, select **Save and reboot**, then sign in and open the DNS page.
   **Expected.** While editing, the DNS table still publishes the original address. After reboot, it publishes the new address and the router is waiting for confirmation.

2. Close the browser while **Keep these settings** is available and leave the trial unanswered.
   **Expected.** The independent Ethernet observer records the countdown near zero, a reboot at the confirmation deadline, and a return to the idle state.

3. Sign in as the next administrator, open the DNS page and refresh the published table.
   **Expected.** The trial banner is gone and the table shows the original address after rollback. Screenshot **3.3** captures that row. The persistence assertion deliberately expects the new address, so it fails and the log records the hostname, expected address and published address.

## Tear down

Restore the commissioned DNS configuration. Verify its saved settings fingerprint and Ethernet management access even when the persistence assertion fails.
