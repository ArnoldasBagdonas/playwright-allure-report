# Apply and decide an A/B firmware trial

## Set up

Start on the commissioned release A. Supply the device-specific A and B update packages and their build manifests. The fixture verifies the package hashes, checks the DUT identity, and records the recovery marker before an upload.

## Test body

1. Upload release B and reconnect to its firmware trial.
   **Expected.** The inactive bank boots the approved update and requests an administrator decision. If the manifest specifies a target kernel, Diagnostics shows that release.
2. Decide the firmware trial and verify the running release.
   **Expected.** Rollback returns to release A, or confirmation keeps release B idle on the new bank.

## Tear down

Roll back a pending B trial or upload and confirm the verified A package if B became the confirmed release. Verify the commissioned bank, version, partition hashes, and settings before clearing the recovery marker.
