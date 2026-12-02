# Restore factory defaults after saving a custom configuration

## Set up

Preserve the EDGE Router’s commissioned profile and a recoverable device backup. Flash the selected release using the bench’s verified provisioning procedure. Record its expected defaults, active partition hashes, factory identity and the factory-permitted management path.

## Test body

1. Add a custom DNS record and try it after Save and reboot.
   **Expected.** The operator can see the new address in the editor. After Save and reboot, the published table contains the custom record and the router asks for confirmation.

2. Use the service before keeping the settings.
   **Expected.** The AP client resolves the custom name. The HTTPS receiver returns the matching request ID. Keep these settings confirms the configuration in EEPROM.

3. Restart independently and use the saved service again.
   **Expected.** A fresh sign-in shows an idle router. The same custom name still reaches the receiver after a USB restart.

4. Preview factory defaults while the saved service still works.
   **Expected.** The factory draft omits the custom record. The running DNS table and a new client request still use the saved destination until the operator applies the defaults.

5. Apply factory defaults and reconnect through the factory interface.
   **Expected.** On the factory management path, the custom entry is gone, a positive control name still resolves, the release defaults match, and the factory device ID is preserved.

6. Keep the factory settings and prove they survive a restart.
   **Expected.** The router acknowledges persistent storage. After another independent restart, the defaults and device identity still match and the trial is closed.

## Tear down

Remove the temporary configuration by restoring the commissioned profile. Verify the original public settings fingerprint and Ethernet management connectivity.
