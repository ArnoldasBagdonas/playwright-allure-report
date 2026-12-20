# Prefer Wi-Fi and check which uplink delivers the request

## Set up

Open the simulated routing page in Chromium with Ethernet preferred. Start the HTTPS receiver on loopback. The simulated Ethernet source is `127.0.0.2` and the Wi-Fi source is `127.0.0.3`.

## Test body

1. Send a request with Ethernet preferred, enter Ethernet metric `20` and Wi-Fi metric `10`, select **Apply preference**, then send a new HTTPS request.
   **Expected.** The page changes from Ethernet to Wi-Fi. Both requests return HTTP 200 and each receipt echoes its request ID. The second receipt shows a new connection and the source changes from `127.0.0.2` to `127.0.0.3`. Screenshots **1.1–1.3** show the original preference, the edited metrics and the applied preference.

## Tear down

Close Chromium, stop the loopback receiver and remove the temporary TLS certificate and key.
