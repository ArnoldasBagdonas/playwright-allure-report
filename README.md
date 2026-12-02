# EDGE Router End-to-End testing

Run end-to-end tests of the EDGE Router with Python, pytest and Playwright. Follow the administrator’s actions live in Chromium, then inspect the expected outcome, full-page screenshots and recorded observations in a single-file Allure report.

For the product behavior behind these journeys, see the *EDGE Router user manual* (Development edition), especially **Save, reconnect and confirm**, **DNS** and **Routing**. [Download the user manual (PDF)](docs/edge-router-user-manual.pdf)

## Quick start

1. **Clone the repository** on your Linux workstation and open it in VS Code.

   ```sh
   git clone git@github.com:ArnoldasBagdonas/playwright-allure-report.git
   cd playwright-allure-report
   code .
   ```

   For HTTPS access, use `https://github.com/ArnoldasBagdonas/playwright-allure-report.git` as the clone URL. For an existing commissioned checkout, open that checkout directly to reuse its private bench settings.

2. **Open the devcontainer.** Install Docker and the recommended **Dev Containers** VS Code extension. On a fresh workstation, complete the [first-time bench setup](#first-time-bench-setup) before opening the container for a hardware run. In the Command Palette, choose **Dev Containers: Reopen in Container** and select **EDGE Router End-to-End testing**. If the checkout already has an older container, choose **Dev Containers: Rebuild and Reopen in Container** to install the viewer. Python, Chromium and Allure run inside the container.

3. **Open the live viewer.** Run this in the VS Code devcontainer terminal.

   ```sh
   make viewer
   ```

   Open **Browser: Open Integrated Browser** in the Command Palette and paste the complete loopback URL printed by Make. On this Linux host-network bench the address opens directly. The viewer normally uses port 6080 and picks the next available port if another application holds it. Keep the viewer beside the terminal. It shows the container desktop until pytest opens Chromium.

4. **Run the router journeys** when the bench is available. In the VS Code **devcontainer terminal**, at the repository root, run

   ```sh
   make report
   ```

   In live mode, Make first checks the desktop connection and prints its URL. Follow the numbered actions in the terminal and the matching browser window in the viewer. During the walk-away scenario the window closes on purpose. The Ethernet observer continues recording the router’s countdown and reboot. The browser reopens for a fresh sign-in.

5. **Open the results.** Open the **EDGE Router End-to-End testing report** file link printed by Make, or open [results/latest/index.html](results/latest/index.html) in a browser on the host. In **Suites → EDGE Router → User journeys**, select a case and expand **Execution → Test body**. Open a numbered screenshot such as **1.2** to see the actual page at that point.

   The combined report includes a deliberate missed-confirmation case. When the router rolls back as designed, its persistence assertion fails and Make returns a nonzero status after publishing the report and snapshot. Hardware-dependent cases identify missing equipment in their skip reasons.

## What the report looks like

**Run overview.** Of 16 cases, five passed, two failed and nine were skipped. One failure demonstrates what happens when an administrator skips confirmation.

![Allure overview showing 5 passed, 2 failed and 9 skipped EDGE Router cases](docs/images/allure-overview.png)

**Scenario.** An administrator discards an unsaved routing change. The management test checks that the original priorities return and router uptime continues.

![Allure suite showing the discard journey, its setup and the expected outcome of each action](docs/images/allure-scenario.png)

**Step evidence.** Each action includes its expected outcome and numbered screenshots. Capture **2.1** shows the pending edit before the administrator selects **Discard changes**.

![Allure execution view with the expected outcome and full-page routing screenshot attached to step 2](docs/images/allure-step-evidence.png)

## Results and sharing

| Location | Contents |
| --- | --- |
| `results/latest/index.html` | Offline Allure report with embedded screenshots, step observations and the pytest log. |
| `results/latest/screenshots/` | Original full-page PNGs grouped by scenario and scope. Names begin with their Allure capture ID and include a readable caption. |
| `results/latest/observations/` | The recorded device timeline and JSON observations from executed steps, including client and receiver evidence when available. |
| `results/latest/pytest.log`, `junit.xml`, `run.json` | Console output, machine-readable verdicts, UTC start time, Git revision and measured firmware identity when available. |
| `results/latest/allure-results/` | Native Allure inputs and attachments for this run. |
| `results/<UTC-start-timestamp>/` | Independent copy of the complete bundle, for example `results/2026-12-01T19-39-41.235183Z/`. |
| `results/harness/` | Offline harness results from `make check`. |

Each `make report` clears `results/latest/` and publishes a new snapshot when report generation finishes. Zip the entire `latest/` directory and send the archive. The recipient can extract it anywhere and open `index.html` offline. To retain a reviewed run in Git, stage `results/latest/` explicitly. Timestamped snapshot directories are ignored. Raw evidence can show network addresses and device identifiers, so review the bundle before publishing it.

For a visual regression run, set `EDGE_QA_VISUAL_REFERENCE` to a reviewed snapshot’s `visual-candidates/` directory inside the container. Use the same browser build and scope. A mismatch attaches the reviewed image and pixel diff to the relevant step.

## Other commands

| Command | Purpose |
| --- | --- |
| `make check` | Run the offline Python and browser checks for the harness. |
| `ROUTER_BROWSER=headless make report` | Run the router report without displaying Chromium. CI uses this mode. |
| `make clear` | Clear the current latest bundle. Previous snapshots and dated research records stay available. |
| `make report-all` | Run the offline harness checks, then publish one report for the router journeys. |

## First-time bench setup

<details>
<summary>Connect a Linux workstation to the router and commission its test profile</summary>

**Connections.** Keep the router’s Ethernet port on the management network and attach its USB serial port to the workstation for firmware identification and independent reboot. For hotspot preflight, start the workstation’s hotspot, connect the router’s Wi-Fi WAN to it, and configure two distinct HTTPS endpoint addresses on host interfaces. The devcontainer shares the Linux host network. Keep the workstation’s normal upstream available.

**Private profile.** Copy the [bench profile example](bench.example.json) to a private bench directory as `bench.local.json`. Set the management IP, link name and TLS certificate name for your router. For mDNS discovery, set `management_ip` to `null` and supply the unit’s advertised `mdns_hostname`. Configure the real hotspot interface, endpoint addresses and an unused test DNS name. Point `credentials_file` to a private text file containing separate `Username: …` and `Password: …` lines. Use container-visible paths for credentials and any private management CA.

**Container access.** Create `.devcontainer/compose.local.yaml` before reopening or rebuilding in VS Code. Replace the example paths, serial device and group ID with your workstation’s values. Use `stat -c '%g' /dev/ttyACM0` to read the device’s group ID.

```yaml
services:
  qa:
    devices:
      - /dev/ttyACM0:/dev/edge-router
    group_add: ["20"]
    environment:
      EDGE_QA_PROFILE: /bench/bench.local.json
    volumes:
      - /absolute/private/bench:/bench
      - /absolute/private/login.txt:/run/edge-qa-login:ro
```

For this mapping, set `usb_port` to `/dev/edge-router`, `state_dir` to `/bench` and `credentials_file` to `/run/edge-qa-login` in the profile. Keep the real profile, credentials and baseline private.

**Bench baseline.** With the commissioned router idle, use its existing firmware measurement record to create a named baseline from the devcontainer terminal. The command checks the running bank, version and active partition hashes and records the public settings digest. The [baseline example](bench.baseline.example.json) illustrates the fields with dummy hashes.

```sh
python -m harness.baseline --bench "$EDGE_QA_PROFILE" \
  --firmware-record /bench/firmware-measurement.json \
  --name commissioned-lab --output /bench/bench.baseline.json
```

Set `baseline_file` to the generated filename. When the firmware changes, keep the previous reference and create a new named one. Run one hardware journey at a time on the same unit.

**Physical scope.** For DNS acceptance, configure `peer` with an independent AP client, its Wi-Fi interface and BSSID, and the router AP as its DNS server. The client must reach both HTTPS endpoints through the router. For dual-WAN routing, put the receiver where it can distinguish both WAN source addresses. Supply optional equipment in `journeys.local.json` beside the profile. Wired LAN, cable failover and factory-reset journeys respectively need an isolated Ethernet segment, controllable cable or port, and a checked flash backup with a restore procedure. Pytest records the reason when required equipment is missing. [Router fixtures](harness/fixtures.py)

</details>

## Where to find the code

| Location | Purpose |
| --- | --- |
| [router_tests/](router_tests/) | Numbered operator scenarios and the live failure example. |
| [harness/](harness/) | [Router](harness/router.py), [Web UI](harness/webui.py), [client](harness/client.py) and [receiver](harness/receiver.py) actors, with [pytest setup and teardown](harness/fixtures.py). |
| [harness_tests/](harness_tests/) | Checks of the automation, including screenshot comparisons, receiver receipts and report generation. |
| [docs/](docs/) | Each numbered scenario has a Markdown file with the same name as its Python test. The same directory holds the product manual and report previews. |
| [scripts/](scripts/) | Report runner and Allure installation. |
| [.devcontainer/](.devcontainer/) and [.vscode/](.vscode/) | Container, live viewer, extension recommendations and pytest discovery. |

Use the `router` fixture for device actions and independent status observations, and `webui` for administrator actions such as `webui.dns.set_record_address(...)`. The `client` sends traffic and the `receiver` records which destination accepted it.

To write a new router journey, follow the [discard routing changes scenario](docs/test_04_active_connection.md). Give it a user-facing title, describe the starting state under **Set up**, pair each numbered action with a bold **Expected.** outcome, and describe how the bench is restored under **Tear down**. The [missed DNS confirmation example](docs/examples/test_missed_dns_confirmation.md) shows how the same format documents a deliberate failure.

## Operator journeys

| Test | User action and evidence |
| --- | --- |
| [Bench preflight](docs/test_00_bench.md) | Identify the installed release, check the hotspot association and both HTTPS destinations, and trace the physical AP-client request to its receiver. |
| [1. Restore factory defaults](docs/test_01_factory_defaults.md) | Save a custom DNS service, verify persistence across reboot, preview factory defaults, apply them and verify the service, access settings and device identity. |
| [2. Route a wired LAN through Wi-Fi WAN](docs/test_02_ethernet_lan.md) | Isolate the Ethernet port, enable LAN and DHCP, obtain a lease, and observe a translated HTTPS request at the receiver. |
| [3. Fail over after cable loss](docs/test_03_cable_failover.md) | Unplug and restore Ethernet while an AP client is active. Measure delivery gaps, both WAN sources and connection continuity. |
| [4. Discard unsaved routing priorities](docs/test_04_active_connection.md) | Edit the uplink preference, leave the draft open, discard it and inspect uptime. The physical case also tracks the same live connection. |
| [5. Try wireless and explicitly revert](docs/test_05_wireless_trial.md) | Save a wireless-priority trial, inspect the applied settings, and revert. The physical case also verifies all three receiver-observed egress paths. |
| [6. Let a settings trial expire](docs/test_06_timeout_rollback.md) | Change the DNS destination and close the browser. The independent observer measures the device deadline and reboot. Reconnect and verify the original destination. |
| [7. When an administrator confirms a DNS change, the next administrator sees the new address after reboot](docs/test_07_confirmed_dns_handover.md) | Confirm the new service address, restart independently, then open a fresh session and compare the published DNS row with the deployment target. Physical scope checks the client and receiver during trial and after restart. |
| [8. Preview a DNS change and restore the original service](docs/test_08_dns_trial.md) | Sample traffic across an unsaved edit and discard, then apply a trial and explicitly revert before the deadline. |
| [Missed DNS confirmation demonstration](docs/examples/test_missed_dns_confirmation.md) | Skip confirmation and sign in after automatic rollback. Compare the published DNS row with the intended address in the same report as the confirmed case. |
