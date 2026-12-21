# EDGE Router End-to-End testing

Run end-to-end tests of the ESP32 EDGE Router, the device under test (DUT), with Python, pytest and Playwright. Follow the administrator’s actions live in Chromium, then inspect the expected outcome, full-page screenshots and recorded observations in a single-file Allure report.

For the product behavior behind these journeys, see the *EDGE Router user manual* (Development edition), especially **Save, reconnect and confirm**, **DNS** and **Routing**. [Download the user manual (PDF)](docs/edge-router-user-manual.pdf)

## Bench topology

| Setup | Equipment | Coverage |
| --- | --- | --- |
| Offline harness | Devcontainer | Tests the Python harness and browser helpers without hardware. |
| Ethernet-only management | DUT, USB serial adapter and a wired management link | Management journeys, including A/B firmware trials when both releases are available. Physical cases are reported as skipped. |
| Dual USB Wi-Fi and direct Ethernet | DUT, USB serial adapter, dedicated USB Ethernet adapter and two USB Wi-Fi adapters | Management journeys plus physical preflight, routing-draft and DNS journeys that use the local client and receivers. See [additional equipment](#additional-equipment) for the other physical cases. |

```mermaid
flowchart LR
    subgraph Bench["Linux bench host · shared network"]
        QA["QA devcontainer<br/>pytest and Playwright"]
        ETH["USB Ethernet adapter<br/>HTTPS receiver A"]
        AP["USB Wi-Fi adapter 1<br/>Bench AP · HTTPS receiver B"]
        STA["USB Wi-Fi adapter 2<br/>Test client"]
    end
    DUT["ESP32 EDGE Router<br/>Device under test"]

    QA ---|"USB serial · firmware identification and reset"| DUT
    ETH <-->|"Direct cable · management HTTPS and wired WAN"| DUT
    AP <-->|"DUT joins bench AP · Wi-Fi WAN"| DUT
    STA -->|"Test client joins DUT AP"| DUT
```

The Linux host manages the adapters through NetworkManager. The devcontainer shares the host network and starts the HTTPS receivers in an isolated routing table. The test client asks the DUT AP for DNS, then sends HTTPS through the DUT to the selected receiver. Receipts record which destination received the request and its DUT WAN source address.

### Additional equipment

| Journey | Equipment or network requirement |
| --- | --- |
| Factory defaults | Factory management access, a verified flash backup and a recovery path to restore the commissioned image and settings. |
| Wired LAN through Wi-Fi WAN | An isolated Ethernet segment, controllable DHCP client, routed receiver and independent management recovery path. |
| Physical wireless-priority trial | One receiver address reachable through both DUT WANs and able to distinguish the two source addresses. |
| Cable failover | The same dual-WAN receiver, independent link observation and a controllable cable or switch port. |

Configure these fixtures in `.bench/journeys.local.json`. Pytest records the equipment reason when a case is skipped. [Router fixtures](scripts/harness/fixtures.py)

## First-time bench setup

### 1. Connect the hardware

Connect the USB serial adapter to the DUT and the workstation. For Ethernet-only management, connect both to the same management network. For the direct-cable setup, connect the DUT Ethernet port straight to the dedicated USB Ethernet adapter and plug in both Wi-Fi adapters. Keep the workstation's normal network connection available on its usual interface.

### 2. Prepare the host and local profile

Install Docker Engine with Compose 2.24.4 or newer and desktop VS Code with the **Dev Containers** extension. Clone the repository on Ubuntu or in the Ubuntu WSL 2 distribution used for Docker. Reopen an existing commissioned checkout to reuse its private bench settings.

```sh
git clone git@github.com:ArnoldasBagdonas/playwright-allure-report.git
cd playwright-allure-report
mkdir -p .bench
```

On Windows, install **usbipd-win** on the host and the VS Code **WSL** extension. The launcher uses the default WSL distribution unless `EDGE_QA_WSL_DISTRO` specifies another one. Windows may ask for administrator approval to attach the devices and the launcher accepts one device per USB vendor/product ID. The two-radio steps below describe the Linux bench.

#### Dual Wi-Fi and direct Ethernet

Install NetworkManager, `python3-gi` and `gir1.2-nm-1.0` on the Linux host. The three dedicated adapters must be visible as Linux network interfaces. One Wi-Fi radio must support AP mode and the other must support client mode.

```sh
cp bench.example.json .bench/bench.json
```

Replace the example interface names, addresses, certificate name and BSSID with those of your bench. Use separate subnets for the direct Ethernet link, the bench AP and the DUT AP.

| Profile fields | What to set |
| --- | --- |
| `dut.management.connect_ipv4` and `isolated_receiver.direct_ethernet.host_ipv4` | Static DUT Ethernet address and host USB Ethernet address on the same subnet. The example uses `192.0.2.20` and `192.0.2.1/24`. Configure the matching DUT address while you have management access. |
| `isolated_receiver.ethernet_interface`, `direct_ethernet.receiver_ipv4` and `bind_ipv4.primary` | Dedicated USB Ethernet interface and receiver A's address. Use the same receiver address in both fields and keep it distinct from the host and DUT addresses. |
| `wifi_uplink` and `bind_ipv4.alternate` | AP radio, SSID, hotspot address and DHCP range. Point the DUT Wi-Fi WAN at this AP. Put receiver B on the hotspot subnet outside the DHCP pool. |
| `dut_ap_client` | Client radio, DUT AP SSID and BSSID, and the DUT AP address as DNS and gateway. Keep `bind_to_interface` enabled for the local USB client. To retain a fixed client IP across reboots, set `station_ipv4` to an unused address with prefix length outside the DUT AP's DHCP pool. |

Give each hotspot a distinct random suffix and WPA2 passphrase. Use `EDGE-QA-DEV-<suffix>` for the bench AP and `EDGE-QA-DUT-<suffix>` for the DUT AP. Save the two matching passphrases in `.bench/wifi-credentials.json` with permissions `0600`.

```json
{
  "bench_ap_passphrase": "<DUT Wi-Fi WAN passphrase>",
  "dut_ap_passphrase": "<DUT access point passphrase>"
}
```

For a shared Ethernet LAN with a DHCP-managed receiver, omit `isolated_receiver.direct_ethernet` and set `bind_ipv4.primary` to `null`. The harness uses the IPv4 address assigned to the wired receiver.

#### Ethernet-only management

Save this example as `.bench/bench.json` and substitute your DUT and host addresses. Assign both HTTPS addresses to the host's management network interface. Preflight checks the primary listener. Management DNS journeys use both addresses.

```json
{
  "management_only": true,
  "dut": {
    "management": {
      "connect_ipv4": "192.0.2.20",
      "router_link": "ethernet",
      "tls_server_name": "edge.lab.example",
      "browser_entry": "hostname"
    },
    "serial_device": "/dev/edge-router",
    "expected_state_file": "expected-dut-state.json"
  },
  "test_service": {
    "dns_record_name": "qa-service.home.arpa",
    "https_listeners": {
      "port": 17443,
      "bind_ipv4": {
        "primary": "192.0.2.10",
        "alternate": "192.0.2.11"
      }
    }
  },
  "firmware_update": {
    "starting_release_directory": "firmware/A",
    "target_release_directory": "firmware/B"
  }
}
```

#### Open the devcontainer

For either profile, set `tls_server_name` to the name on the DUT certificate. For mDNS discovery, replace `connect_ipv4` with `discover_mdns_hostname`. Use `browser_entry` to choose the hostname or IPv4 address shown in Chromium. If the DUT uses a private CA, set `dut.management.ca_file` to a container-visible path.

Create `.bench/router-login.txt` with separate `Username: …` and `Password: …` lines and restrict it to `0600`. Keep credentials and device-specific records in the Git-ignored `.bench/` directory.

From the host, run the launcher and approve the serial adapter. For the direct-cable bench, also approve the dedicated Ethernet adapter and both Wi-Fi radios. Press **Enter** to approve each listed dongle or **n** to skip it.

```sh
make devcontainer
```

The launcher uses VS Code's bundled JavaScript runtime. It generates `.devcontainer/compose.local.yaml` with the approved USB devices, maps the serial adapter to `/dev/edge-router`, and mounts the login file read-only at `/run/edge-qa-login`. Python, Chromium and Allure run inside the container.

For the direct-cable bench, check the launcher output for **Bench Wi-Fi ready**. Confirm that the DUT joined the bench AP and the second adapter joined the expected DUT AP before running physical cases. NetworkManager keeps these bench connections on the host through container rebuilds. Rerun the launcher after a host network restart. With Node.js available on the host, run `node .devcontainer/devcontainer.cjs --configure-bench-wifi` to reconnect the approved adapters after any active test run finishes.

### 3. Commission the DUT

Finish any trial so the DUT is idle. Set `test_service.dns_record_name` to an unused name reserved for the tests. Place the verified firmware measurement record for the running release in `.bench/firmware-measurement.json`. The record needs `reported_version`, `active_bank`, and `observed_partition_sha256` for `linux` and `rootfs` under its `firmware` key. Include the verified `update_package_sha256` for A/B firmware journeys.

From the devcontainer terminal, generate the expected state.

```sh
python -m scripts.harness.baseline --bench .bench/bench.json \
  --firmware-record .bench/firmware-measurement.json \
  --name commissioned-lab --output .bench/expected-dut-state.json
```

Set `dut.expected_state_file` to that filename relative to the profile. The command verifies the installed release and records its settings fingerprint and firmware measurements. Create a new named reference when commissioning a different release or configuration. During setup, each hardware case verifies the commissioned settings, management link, firmware version, active bank and both partition hashes. Run one hardware journey at a time on the same unit.

#### Firmware update input

Put the commissioned release's `firmware-update.bin` and `build-manifest.json` in `.bench/firmware/A/` and the target release's matching files in `.bench/firmware/B/`. Both packages must be provisioned for the same DUT and accept the bench login. Set `firmware_update.target_release_directory` if the B package is stored elsewhere. The A and B directory names identify the release inputs. The test derives the target bank from the commissioned active bank. Firmware cases are skipped if a release or the commissioned A package hash is missing.

The firmware journeys exercise explicit rollback and confirmation through the router UI. Teardown rolls back a pending target trial or reinstalls the starting release after confirmation. It checks the original bank, version, partition hashes and settings before clearing the recovery marker.

## Run tests and view results

1. **Open the live viewer.** Run `make viewer` in the devcontainer terminal and open the printed loopback URL with **Browser: Open Integrated Browser** in the VS Code Command Palette. The viewer normally uses port 6080 and shows the desktop until pytest opens Chromium.
2. **Run the router journeys.** Run `make report` in the devcontainer terminal. Follow the numbered actions in the terminal and browser. During the walk-away scenario the window closes while the Ethernet observer records the countdown and reboot. The browser then reopens for a fresh sign-in.
3. **Open the results.** In the Dev Container Explorer, right-click `results/latest/index.html` and choose **Open in Integrated Browser**. Enable `workbench.browser.enableRemoteProxy` and set `workbench.browser.dataStorage` to `default` for direct remote-file previews. If VS Code reports an untrusted folder, use **Workspaces: Manage Workspace Trust** in the Dev Container window, trust this project folder, and reopen the report. You can also use the host file link printed by Make. [VS Code integrated browser](https://code.visualstudio.com/docs/debugtest/integrated-browser#_open-remote-html-files)
4. **Inspect a case.** Under **Suites → EDGE Router → User journeys**, select a case and expand **Execution → Test body**. Open a numbered screenshot such as **1.2** to view the browser page at that point. Skips report which requirement is missing.

## Measured direct-cable run

On 21 December 2026, the direct-cable bench ran both management and physical scopes. **13 of 17 cases passed, four were skipped, and none failed or errored.** The passes included physical preflight, all three physical DNS scenarios and both firmware trial decisions. The four skips are the cases in [Additional equipment](#additional-equipment).

The saved run started at `20:05:30 UTC`. It recorded test revision `ee755aefe2c30c3143552c2b5db8fa1f81b28b4a` and commissioned firmware `a37878516b4b10817af707156b496c386f9fa3ba-dirty` on bank A. The local snapshot at `results/2026-12-21T20-05-30.949532Z/` contains the exact kernel and root filesystem hashes in `run.json` and the case-level outcomes and skip reasons in `junit.xml`.

## What the report looks like

**Historical example.** This 16-case report shows five passes, two failures and nine skips. One failure demonstrates what happens when an administrator skips confirmation.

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
| `results/report-png/` | Numbered A4 portrait browser screenshots from `make report-png`. |
| `results/harness/` | Offline harness results from `make test-harness`. |

Each `make report` clears `results/latest/` and publishes a new snapshot when report generation finishes. Zip the entire `latest/` directory and send the archive. The recipient can extract it anywhere and open `index.html` offline. The generated report and timestamped snapshots are ignored by Git. Raw evidence can show network addresses and device identifiers, so review the bundle before publishing it.

For a visual regression run, set `EDGE_QA_VISUAL_REFERENCE` to a reviewed snapshot’s `visual-candidates/` directory inside the container. Use the same browser build and scope. A mismatch attaches the reviewed image and pixel diff to the relevant step.

### Research appendix

Run `make report-png` in the devcontainer to capture a saved report in headless Chromium. All pages use the narrow integrated-browser viewport. Charts finish drawing before capture. The export starts with Overview, Categories, Suites, Graphs and Timeline, then captures a full-width Behaviors index. Both indexes are sorted by test ID. The case details follow the Behaviors index in the same order with recorded evidence expanded. Long cases continue across multiple pages. The shared pytest log appears once. The Packages overview closes the export.

The output is a sequence of 1240 × 1754 PNGs in `results/report-png/`, starting at `000.png`. A new export updates the numbered PNGs.

```sh
python -m scripts.export_report_png --report results/latest/index.html --timezone Europe/Vilnius
```

## Make commands

| Command | Where to run it | Purpose |
| --- | --- | --- |
| `make devcontainer` | Host | Approve USB devices and open the QA devcontainer. |
| `make viewer` | Devcontainer | Start the desktop viewer and print its URL. |
| `make report` | Devcontainer | Run the router tests with the live Chromium viewer and generate an Allure report. |
| `make report-headless` | Devcontainer | Run the same router tests and generate an Allure report without opening the viewer. Uses the same physical bench. |
| `make report-png` | Devcontainer | Capture numbered A4 portrait PNGs from the existing report. |
| `make test-harness` | Devcontainer | Test the Python harness and its browser helpers offline. |
| `make recover-bench` | Devcontainer | Verify the commissioned state and clear the recovery marker when checks pass. |

## When a run is blocked for recovery

Journeys that change the DUT set a recovery marker before the change and clear it after verifying restoration. If a run is interrupted or teardown cannot verify restoration, the marker stays in place. The next report stops before opening the viewer or starting pytest. The terminal prints **Bench recovery required**, the recorded operation, marker path and recovery command. The previous report stays available. If a marker is left during a suite, pytest stops before running another case that reaches the bench.

Run `make recover-bench` to check the management link, idle settings, firmware version and active bank against the commissioned reference, and read the kernel and root filesystem hashes over USB. It archives the active marker only after those checks pass. If a check fails, the marker stays in place and the terminal identifies what to inspect. For an unconfirmed settings trial, check the router Overview and wait for automatic rollback before retrying. The command verifies the installed state without writing settings or firmware.

If recovery reports a leftover DNS test record, sign in to the DUT at the management address printed in the error. In **DNS**, select **Remove** next to that record, then select **Save and reboot**. Sign in again and select **Keep these settings** before retrying recovery.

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
│   ├── export_report_png.py    # Captures the Allure report as numbered A4 PNGs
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
│   ├── wifi-credentials.json   # Optional private passwords for the two bench Wi-Fi links
│   ├── expected-dut-state.json # Generated reference selected by the profile
│   ├── firmware-measurement.json # Verified firmware measurements for commissioning
│   ├── flashed.json            # Verified flash record, when available
│   └── firmware/
│       ├── A/                  # Starting release package and manifest
│       └── B/                  # Target update package and manifest
├── docs/                       # Scenario documentation and router manual
├── results/                    # Generated reports and run snapshots, ignored
├── bench.example.json          # Dual Wi-Fi and direct Ethernet profile template
├── conftest.py                 # Shared pytest setup
├── pytest.ini
├── Makefile
└── README.md
```

Use the `router` fixture for device actions and independent status observations, and `webui` for administrator actions such as `webui.dns.set_record_address(...)`. The `client` sends traffic and the `receiver` records which destination accepted it.

To write a new router journey, follow the [discard routing changes scenario](docs/test_04_active_connection.md). Give it a user-facing title, describe the starting state under **Set up**, pair each numbered action with a bold **Expected.** outcome, and describe how the bench is restored under **Tear down**. The [missed DNS confirmation example](docs/examples/test_missed_dns_confirmation.md) shows how the same format documents a deliberate failure.

## Operator journeys

| Test | User action and evidence |
| --- | --- |
| [Bench preflight](docs/test_00_bench.md) | Identify the installed release and check the management link and primary listener. When enabled, verify the Wi-Fi WAN and trace the AP client request to its HTTPS receiver. |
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
