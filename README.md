# EDGE Router End-to-End testing

Run end-to-end tests of the EDGE Router with Python, pytest and Playwright. Follow the administrator’s actions live in Chromium, then inspect the expected outcome, full-page screenshots and recorded observations in a single-file Allure report.

For the product behavior behind these journeys, see the *EDGE Router user manual* (Development edition), especially **Save, reconnect and confirm**, **DNS** and **Routing**. [Download the user manual (PDF)](docs/edge-router-user-manual.pdf)

## Quick start

1. **Clone the repository** on Ubuntu or in your Ubuntu WSL 2 distribution.

   ```sh
   git clone git@github.com:ArnoldasBagdonas/playwright-allure-report.git
   cd playwright-allure-report
   ```

   For HTTPS access, use `https://github.com/ArnoldasBagdonas/playwright-allure-report.git` as the clone URL. For an existing commissioned checkout, open that checkout directly to reuse its private bench settings.

2. **Open the devcontainer.** Install Docker Engine with Compose 2.24.4 or newer and the VS Code **Dev Containers** extension. Complete the [first-time bench setup](#first-time-bench-setup) for a hardware run. From the host terminal, run:

   ```sh
   make devcontainer
   ```

   On Ubuntu and Windows, the launcher lists removable USB dongles and asks which to pass through before opening VS Code. Press **Enter** to approve or **n** to skip each device. On Windows, use an Ubuntu WSL 2 distribution with Docker Engine and the VS Code **WSL** extension, and install **usbipd-win** on Windows. The launcher uses the default WSL distribution unless `EDGE_QA_WSL_DISTRO` specifies another one. Windows may ask for administrator approval to share a selected dongle. The launcher runs on VS Code’s bundled JavaScript runtime. Python, Chromium and Allure run inside the container.

3. **Open the live viewer.** Run this in the VS Code devcontainer terminal.

   ```sh
   make viewer
   ```

   Open **Browser: Open Integrated Browser** in the Command Palette and paste the complete loopback URL printed by Make. On this Linux host-network bench the address opens directly. The viewer normally uses port 6080 and picks the next available port if another application holds it. Keep the viewer beside the terminal. It shows the container desktop until pytest opens Chromium.

4. **Run the router journeys** when the bench is available. In the VS Code **devcontainer terminal**, at the repository root, run

   ```sh
   make report
   ```

   After the bench check, live mode checks the desktop connection and prints its URL. Follow the numbered actions in the terminal and the matching browser window in the viewer. During the walk-away scenario the window closes on purpose. The Ethernet observer continues recording the router’s countdown and reboot. The browser reopens for a fresh sign-in.

5. **Open the results.** In the Dev Container Explorer, right-click `results/latest/index.html` and choose **Open in Integrated Browser**. Enable `workbench.browser.enableRemoteProxy` and set `workbench.browser.dataStorage` to `default` for direct remote-file previews. If VS Code reports that the file is outside a trusted folder, run **Workspaces: Manage Workspace Trust** in the Dev Container window and trust this project folder, then reopen the report from Explorer. The host browser can also open the **EDGE Router End-to-End testing report** file link printed by Make. [VS Code integrated browser](https://code.visualstudio.com/docs/debugtest/integrated-browser#_open-remote-html-files)

   In **Suites → EDGE Router → User journeys**, select a case and expand **Execution → Test body**. Open a numbered screenshot such as **1.2** to see the actual page at that point. Hardware-dependent cases identify missing equipment in their skip reasons.

## What the report looks like

**Run overview.** In the example run shown here, of 16 cases, five passed, two failed and nine were skipped. One failure demonstrates what happens when an administrator skips confirmation.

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
| `results/harness/` | Offline harness results from `make test-harness`. |

Each `make report` clears `results/latest/` and publishes a new snapshot when report generation finishes. Zip the entire `latest/` directory and send the archive. The recipient can extract it anywhere and open `index.html` offline. The generated report and timestamped snapshots are ignored by Git. Raw evidence can show network addresses and device identifiers, so review the bundle before publishing it.

For a visual regression run, set `EDGE_QA_VISUAL_REFERENCE` to a reviewed snapshot’s `visual-candidates/` directory inside the container. Use the same browser build and scope. A mismatch attaches the reviewed image and pixel diff to the relevant step.

## Make commands

| Command | Where to run it | Purpose |
| --- | --- | --- |
| `make devcontainer` | Host | Approve USB devices and open the QA devcontainer. |
| `make viewer` | Devcontainer | Start the desktop viewer and print its URL. |
| `make report` | Devcontainer | Run the router tests with the live Chromium viewer and generate an Allure report. |
| `make report-headless` | Devcontainer | Run the same router tests and generate an Allure report without opening the viewer. Uses the same physical bench. |
| `make test-harness` | Devcontainer | Test the Python harness and its browser helpers offline. No router is needed. |

## When a run is blocked for recovery

Journeys that change the DUT set a recovery marker before the change and clear it after verifying restoration. If a run is interrupted or teardown cannot verify restoration, the marker stays in place. The next report stops before opening the viewer or starting pytest. The terminal prints **Bench recovery required**, the recorded operation, marker path and recovery command. The previous report stays available. If a marker is left during a suite, pytest stops before running another case that reaches the bench.

Run `make recover-bench` to check the management link, idle settings, firmware version and active bank against the commissioned reference, and read the kernel and root filesystem hashes over USB. It archives the active marker only after those checks pass. If a check fails, the marker stays in place and the terminal identifies what to inspect. For an unconfirmed settings trial, check the router Overview and wait for automatic rollback before retrying. The command verifies the installed state without writing settings or firmware.

If recovery reports a leftover DNS test record, sign in to the DUT at the management address printed in the error. In **DNS**, select **Remove** next to that record, then select **Save and reboot**. Sign in again and select **Keep these settings** before retrying recovery.

## First-time bench setup

<details>
<summary>Connect a Linux workstation to the router and commission its test profile</summary>

**Connections.** Keep the router’s Ethernet port on the management network and attach its USB serial port to the workstation for firmware identification and independent reboot. For hotspot preflight, start the workstation’s hotspot, connect the router’s Wi-Fi WAN to it, and configure two distinct HTTPS endpoint addresses on host interfaces. The devcontainer shares the Linux host network. Keep the workstation’s normal upstream available.

**Private profile.** Copy the [bench profile example](bench.example.json) to `.bench/bench.json`. In `dut.management`, set `connect_ipv4` to the router management address or use `discover_mdns_hostname` for the router’s advertised mDNS name. Set `router_link` to the management link and `tls_server_name` to the name on the router certificate. Set `browser_entry` to `hostname` or `ipv4` to choose the address shown in Chromium. Set `dut.serial_device` to the adapter path inside the container.

The harness adds `test_service.dns_record_name` to the router temporarily in the DNS journeys. `test_service.https_listeners.bind_ipv4` and `port` identify the two HTTPS destinations hosted by the bench. Set `wifi_uplink.bench_ap_interface` to the bench’s Wi-Fi access point interface when testing Wi-Fi uplink. Create `.bench/router-login.txt` with separate `Username: …` and `Password: …` lines and restrict its permissions to `0600`. The `.bench/` directory is Git-ignored. Use a container-visible path for any private management CA.

For a bench using Ethernet management only, set `"management_only": true` in its private profile. `make report` records physical cases and the hotspot preflight as skipped with their equipment reasons. Set it to `false` when the physical bench and its access point are ready.

**Container access.** Run `make devcontainer` from the host and approve the ESP32 serial adapter. The launcher writes the ignored `.devcontainer/compose.local.yaml` override with the approved devices and the read-only login mount at `/run/edge-qa-login`. The harness uses `.bench/bench.json` by default. Keep the bench profile, login, and expected DUT state private.

**Expected DUT state.** With the commissioned router idle, use its verified firmware measurement record to create a named reference from the devcontainer terminal. The generated file records the firmware version, active bank, kernel and root filesystem hashes, settings fingerprint, and the hash of the source firmware measurement record. Create it when commissioning a release or configuration. Each hardware test checks this reference during setup.

```sh
python -m scripts.harness.baseline --bench .bench/bench.json \
  --firmware-record .bench/firmware-measurement.json \
  --name commissioned-lab --output .bench/expected-dut-state.json
```

Set `dut.expected_state_file` to the generated filename, relative to the bench profile. Keep previous references when commissioning a different firmware release. Store a verified flash record as `.bench/flashed.json` when available. Run one hardware journey at a time on the same unit.

**Firmware update journeys.** Put the commissioned release’s `firmware-update.bin` and `build-manifest.json` in `.bench/firmware/A/` and the target release’s matching files in `.bench/firmware/B/`. A and B label the release inputs. The expected state supplies the starting bank, and the test derives the target bank from it. Commissioning carries forward `firmware.update_package_sha256` when the verified measurement record identifies the exact starting update package. The firmware cases are skipped if either release is missing or the expected state lacks that package hash.

The cases exercise explicit rollback and confirmation through the router UI. Teardown rolls back a pending target trial or reinstalls the verified starting release after confirmation. It checks the original bank, version, partition hashes and settings before clearing the recovery marker. A retained marker stops later hardware cases until the bench has been recovered.

**Physical scope.** For DNS acceptance, configure `dut_ap_client` with the independent client’s Wi-Fi interface, the DUT access point’s BSSID, and the router AP’s DNS and gateway address. The client must reach both HTTPS endpoints through the router. For dual-WAN routing, put the receiver where it can distinguish both WAN source addresses. Supply optional equipment in `journeys.local.json` beside the profile. Wired LAN, cable failover and factory-reset journeys respectively need an isolated Ethernet segment, controllable cable or port, and a checked flash backup with a restore procedure. Pytest records the reason when required equipment is missing. [Router fixtures](scripts/harness/fixtures.py)

</details>

## Repository layout

```text
playwright-allure-report/
├── .devcontainer/
│   ├── devcontainer.json       # VS Code launch configuration
│   ├── devcontainer.cjs        # Host launcher and USB approval
│   ├── Dockerfile
│   ├── requirements.txt       # Pinned Python dependencies installed in the image
│   ├── compose.yaml            # Base container service
│   ├── compose.local.yaml      # Generated USB and login mounts, ignored
│   ├── install-allure.sh       # Installs the pinned Allure CLI in the devcontainer image
│   └── start-viewer.sh
├── scripts/
│   ├── run_dut_tests.py        # Runs DUT tests and publishes the Allure report
│   ├── harness/                # Shared router, browser, serial, and evidence code
│   └── harness_tests/          # Offline tests of the harness
├── dut_tests/
│   ├── conftest.py             # Device test fixtures and evidence hooks
│   ├── test_00_bench.py        # Bench preflight
│   ├── test_01_…               # Device scenarios
│   ├── test_09_firmware_update.py  # Firmware trial rollback and confirmation
│   └── examples/              # Intentional missed-confirmation demonstration
├── .bench/                     # Ignored private bench inputs and records
│   ├── bench.json              # Local bench profile
│   ├── router-login.txt        # Router credentials
│   ├── expected-dut-state.json # Generated reference selected by the profile
│   ├── flashed.json            # Verified flash record, when available
│   └── firmware/
│       ├── A/                  # Starting release package and manifest
│       └── B/                  # Target update package and manifest
├── docs/                       # Scenario documentation and router manual
├── results/                    # Generated reports and run snapshots, ignored
├── bench.example.json          # Tracked bench template
├── conftest.py                 # Shared pytest setup
├── pytest.ini
├── Makefile
└── README.md
```

DUT means device under test.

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
| [9. Apply and decide an A/B firmware trial](docs/test_09_firmware_update.md) | Upload the target release, verify it boots in trial mode, then roll back or confirm and verify the resulting release. |
| [Missed DNS confirmation demonstration](docs/examples/test_missed_dns_confirmation.md) | Skip confirmation and sign in after automatic rollback. The example shows the persistence assertion failing after verified rollback. |
