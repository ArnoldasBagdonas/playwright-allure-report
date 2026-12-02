# Unsaved routing changes leave active connections uninterrupted

## Set up

Sign in to the EDGE Router in a fresh browser session and read the confirmed Ethernet and Wi-Fi priorities. In physical scope, establish one persistent HTTPS connection from an AP client through Ethernet.

## Test body

1. Edit the uplink priorities and leave the draft open.
   **Expected.** The editor shows the proposed Wi-Fi preference. The active settings still prefer Ethernet while the draft is open.

2. Discard the edit and read the restored priorities.
   **Expected.** Discard changes restores both displayed priorities. The router has neither a pending draft nor a trial.

3. Inspect the connection and router observations spanning the edit and discard.
   **Expected.** The observer sees continuous uptime and one idle transaction. In physical scope, every sampled request succeeds on the original connection and Ethernet egress.

## Tear down

Close the client connection, release the observer and verify the commissioned public configuration. A management run reports UI and uptime evidence only.
