# Roll back unconfirmed settings after timeout

## Set up

On the EDGE Router, confirm a DNS record pointing at the primary receiver. Start an independent read-only Ethernet observer. Physical acceptance also needs a client on the router AP and two reachable HTTPS endpoints.

## Test body

1. Try a different DNS destination and observe it during the trial.
   **Expected.** The draft shows the secondary address before submission. After reboot, the running DNS table publishes it and the router asks for confirmation. Physical scope also requires a matching HTTPS receipt.

2. Close the browser and observe the device deadline independently.
   **Expected.** With the browser closed, the Ethernet observer records the countdown near zero, a new boot at the device deadline within the measured tolerance, and a return to idle.

3. Sign in again and use the original destination after automatic rollback.
   **Expected.** A fresh session shows the original DNS destination and no trial or draft. Physical scope requires successful DNS and HTTPS through the restored path.

## Tear down

Remove the temporary DNS record, check the original settings fingerprint, and retain the deadline, reboot, recovery and endpoint evidence.
