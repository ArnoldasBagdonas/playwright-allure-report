# Preview a DNS change, try the new destination and restore the original service

## Set up

Sign in over the management interface. Prepare a confirmed service record at the primary destination and start the independent status observer. Physical scope also starts both HTTPS destinations and uses an AP client with its own network path.

## Test body

1. Preview the alternative DNS address and discard the draft.
   **Expected.** The draft editor shows the proposed address while the published row stays at the primary address. Discard restores the editor. Throughout the edit, every DNS sample identifies the primary destination and the router stays on one boot and idle transaction. In physical scope, the same destination receives every sampled client request.

2. Save the alternative destination and reconnect during its trial.
   **Expected.** The router acknowledges the save, reboots into a timed trial and publishes the alternative address. In physical scope, the AP client resolves the service by name and the alternative HTTPS destination echoes its request ID.

3. Revert the trial and sign in again to the original service.
   **Expected.** The browser submits the active transaction ID. An independent observer records a restart before the automatic deadline. A fresh sign-in shows the original address with no pending decision. In physical scope, a fresh client request reaches the primary HTTPS destination again.

## Tear down

Remove the temporary service record and verify the commissioned public configuration and Ethernet management access. Archive the numbered full-page captures, status timeline and traffic observations with the case.
