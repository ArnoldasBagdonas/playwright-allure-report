"""Function-scoped setup and restoration of the EDGE Router for each operator journey."""
from contextlib import ExitStack, contextmanager
from functools import partial
import hashlib
import http.client
import json
from pathlib import Path
import tempfile
import time

import allure
import pytest
from playwright.sync_api import sync_playwright

from .browser import launch_chromium
from .baseline import BenchBlocked, digest, lock_device, read_reference, require_recovered_bench
from .bench import RunEvidence, attach_observation, run_equipment
from .bench_profile import read_bench_profile
from .firmware import FirmwareRelease, FirmwareUpdate, verify_expected_firmware
from .webui import BrowserObserver, RouterWebUi
from .router import ManagementApi, Router, StatusObserver
from .serial_control import active_image_fingerprints
from .client import NetworkClient, TrafficClient
from .receiver import Receiver


def wait_for_management(transport, states=None, timeout=150):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            status = transport.status()
            if "state" in status and (states is None or status["state"] in states):
                return status
        except (OSError, http.client.HTTPException):
            pass
        time.sleep(2)
    raise TimeoutError("The management interface did not return to a usable state")


def cleanup_priorities(board, original):
    status = wait_for_management(board.management, {"idle", "awaiting_confirmation", "staged"})
    settings = board.management.public_settings()
    for key in ("ETH_METRIC", "WIFI_METRIC"):
        settings[key] = original[key]
    if digest(settings) != digest(original):
        raise RuntimeError("Other settings changed during the journey; recovery marker retained")
    if status["state"] in ("awaiting_confirmation", "staged"):
        board.web_ui.sign_in()
        if status["state"] == "staged":
            board.web_ui.click_discard_changes()
        else:
            previous = board.current_status()
            since = time.monotonic()
            board.web_ui.click_revert()
            board.observer.wait_for_reboot(previous, since)
    elif status["state"] != "idle":
        raise RuntimeError("Settings transition still in progress; recovery marker retained")


@pytest.fixture
def bench_scope(request):
    return getattr(request, "param", "physical")


@pytest.fixture
def bench_profile(request):
    profile = Path(request.config.getoption("--bench")).resolve()
    if not profile.is_file():
        pytest.skip("Bench unavailable — local profile missing")
    return profile, read_bench_profile(profile, resolve_receivers=True)


@pytest.fixture
@allure.title("Connect to the commissioned router and start the independent status observer")
def router(request, bench_scope, bench_profile):
    allure.dynamic.parameter("Evidence scope", bench_scope)
    profile, config = bench_profile
    if config.get("management_only") and bench_scope == "physical":
        if config.get("peer", {}).get("bind_to_interface"):
            pytest.skip("Bench unavailable — the local AP and client links are not commissioned. Check the host launcher and .bench/wifi-credentials.json")
        pytest.skip("Bench unavailable — physical test equipment is not configured")
    rig_path = profile.parent / config.get("journey_profile", "journeys.local.json")
    rig = json.loads(rig_path.read_text()) if rig_path.is_file() else {}
    evidence = RunEvidence(request.config.edge_run / "events.jsonl", bench_scope)
    evidence.case, evidence.nodeid = request.node.originalname or request.node.name, request.node.nodeid
    with ExitStack() as stack:
        try:
            marker = stack.enter_context(lock_device(profile, config))
            require_recovered_bench(profile, marker)
        except BenchBlocked as blocked:
            pytest.exit(str(blocked), returncode=pytest.ExitCode.USAGE_ERROR)
        pw = stack.enter_context(sync_playwright())

        def open_ui(settings, transport, ui=None):
            origin, args = transport.browser_route()
            launch = partial(launch_chromium, pw.chromium, executable_path=settings.get("chrome"), args=args)
            if ui is None:
                trace_dir = None
                if request.config.getoption("--bench-trace"):
                    trace_dir = request.config.edge_run / "traces" / (evidence.case + "-" + bench_scope)
                    trace_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
                ui = RouterWebUi(launch, transport, origin, trace_dir)
                stack.callback(ui.shutdown)
            else:
                ui.launch, ui.transport, ui.origin = launch, transport, origin
            return ui

        def start_observer(transport):
            observer = StatusObserver(transport, evidence)
            observer.thread.start()
            stack.callback(observer.close)
            return observer

        def open_management(settings, ui):
            transport = ManagementApi(settings)
            wait_for_management(transport)
            return transport, open_ui(settings, transport, ui), start_observer(transport)

        with allure.step("Open the router sign-in page"):
            management = ManagementApi(config)
            ui = open_ui(config, management)
            ui.observer = BrowserObserver(ui, evidence, request.config.getoption("--visual-reference"))
            ui.open_sign_in_page()
            ui.observer.capture_full_page("setup.1", "Router sign-in before entering credentials")

        with allure.step("Check the bench configuration and the installed firmware"):
            reference = read_reference(profile, config)
            original = management.public_settings()
            status = management.status()
            if digest(original) != reference["settings_sha256"] or status["state"] != "idle":
                raise RuntimeError("The commissioned idle profile is required")
            if status[config["management_link"]]["address"] != management.ip:
                raise RuntimeError("Management address is on a different interface")
            firmware = management.get("/api/firmware/status")
            if firmware["state"] != "idle":
                raise RuntimeError("The commissioned firmware must be idle")
            if firmware["active_bank"] != reference["active_bank"] or firmware["version"] != reference["firmware_version"]:
                raise RuntimeError("Installed bank or version differs from the commissioned image")
            try:
                hashes = active_image_fingerprints(config)
            except (OSError, RuntimeError) as error:
                pytest.exit(
                    f"Bench verification stopped. {error}\n"
                    "Check the DUT USB serial interface before starting another run.",
                    returncode=pytest.ExitCode.USAGE_ERROR,
                )
            expected = reference["partition_sha256"]
            request.config.edge_metadata["firmware"] = {
                "version": firmware["version"], "active_bank": firmware["active_bank"], "partition_sha256": hashes,
                "baseline": reference["name"], "firmware_record_sha256": reference["firmware_record_sha256"],
            }
            attach_observation("Partition SHA-256", {"reference": reference["name"], "expected": expected,
                                                    "observed": hashes})
            if set(expected) != {"linux", "rootfs"}:
                raise RuntimeError("The reference must identify both active partitions")
            mismatches = [f"{key}: expected {expected.get(key)}, observed {hashes.get(key)}"
                          for key in sorted(expected.keys() | hashes.keys()) if expected.get(key) != hashes.get(key)]
            if mismatches:
                raise RuntimeError("Commissioned firmware mismatch: " + "; ".join(mismatches))
        with allure.step("Sign in over the verified management interface"):
            ui.submit_sign_in()
        observer = start_observer(management)
        board = Router(config, management, ui, observer, evidence, marker, reference)
        board.partition_sha256 = hashes
        board.open_management = open_management
        board.rig = rig
        board.physical = bench_scope == "physical"
        board.traffic = None
        board.stack = stack
        board.receiver = Receiver()
        request.node.journey_board = board
        allure.dynamic.parameter("Visual evidence", "Reviewed reference" if ui.observer.reference_dir else "Full-page captures")
        yield board


def equipment(router, name, description, *commands):
    spec = router.rig.get(name)
    if not spec:
        pytest.skip("Bench unavailable — " + description)
    missing = [key for key in commands if not spec.get(key)]
    if missing:
        raise ValueError(f"{name} profile missing {', '.join(missing)}")
    return spec


def prepare_traffic(router, receiver_name, *, require_both_wans=False):
    if not router.physical:
        return
    peer = router.config.get("peer", {})
    if (receiver_name == "ap_receiver" and not require_both_wans and receiver_name not in router.rig
            and peer.get("bind_to_interface")):
        directory = Path(router.stack.enter_context(tempfile.TemporaryDirectory()))
        endpoint = router.receiver.start_local_readings(router.config, directory, router.stack)
        spec = dict(peer, **endpoint, gateway=peer["dns"])
    else:
        if require_both_wans:
            description = "one receiver address routed through both WAN links"
        elif receiver_name == "wired_receiver":
            description = "wired client and routed receiver"
        else:
            description = "AP client and routed receiver"
        spec = equipment(router, receiver_name, description)
    if receiver_name == "ap_receiver" and not spec.get("bssid"):
        raise ValueError("An AP client receiver profile requires the expected BSSID")
    if require_both_wans:
        links = router.management.status()
        if any(not links[k]["connected"] or not links[k]["address"] for k in ("ethernet", "client")):
            pytest.skip("Bench unavailable — both WAN links must be connected and addressed")
        if links["ethernet"]["address"] == links["client"]["address"]:
            raise RuntimeError("The receiver cannot distinguish the two egress addresses")
    router.traffic = TrafficClient(spec, router.receiver.observer.record_response)
    router.stack.callback(router.traffic.close)


def prepare_dns_endpoints(router, *, labels=("A", "B")):
    if router.physical and not router.config.get("peer"):
        pytest.skip("Bench unavailable — physical access-point client")
    if router.physical and router.config["peer"]["dns"] != router.observer.read_interfaces()["ap"]["address"]:
        raise ValueError("The physical DNS client must use the router AP as its resolver")
    temp = Path(router.stack.enter_context(tempfile.TemporaryDirectory()))
    router.endpoints = router.receiver.start_dns_listeners(router.config, temp, router.stack, labels=labels)
    if router.physical and any(v.get("exit_code") != 0 for v in router.endpoints.self_checks.values()):
        pytest.skip("Bench unavailable — both controlled HTTPS endpoints must be reachable")


def check_restoration(router):
    final = ManagementApi(router.config)
    status = wait_for_management(final, {"idle"})
    if (status[router.config["management_link"]]["address"] != final.ip
            or digest(final.public_settings()) != router.reference["settings_sha256"]):
        raise RuntimeError("Could not restore the idle commissioned bench")
    router.evidence.log("restored", all_public_settings_match=True)
    attach_observation("Bench restoration", {"idle": True, "settings_sha256": router.reference["settings_sha256"]})


@contextmanager
def commissioned_change(router, reason, **recovery_details):
    """Retain the recovery marker when restoration raises or is interrupted."""
    record = dict(operation=reason, before=router.reference["settings_sha256"], **recovery_details)
    router.marker.write_text(json.dumps(record))
    yield
    check_restoration(router)
    router.marker.unlink()


@pytest.fixture
@allure.title("Prepare a confirmed service address and restore it after the journey")
def confirmed_dns_record(router):
    try:
        router.prepare_dns_record(router.endpoint_addresses["A"])
        yield
    finally:
        with allure.step("Restore the commissioned DNS configuration and Ethernet access"):
            router.restore()
            check_restoration(router)


@pytest.fixture
@allure.title("Prepare both controlled DNS destinations")
def dns_endpoints(router):
    if router.physical:
        prepare_dns_endpoints(router)


@pytest.fixture
@allure.title("Start the HTTPS listeners for the bench preflight")
def bench_dns_endpoints(router):
    labels = ("A",) if router.config.get("management_only") else ("A", "B")
    prepare_dns_endpoints(router, labels=labels)


def require_ethernet_preference(router):
    original = router.management.public_settings()
    if int(original["ETH_METRIC"]) >= int(original["WIFI_METRIC"]):
        pytest.skip("Bench unavailable — Ethernet must initially have the preferred metric")
    return original


@pytest.fixture
@allure.title("Prepare Ethernet-preferred routing and restore the original priorities")
def ethernet_preferred(router):
    original = require_ethernet_preference(router)
    with commissioned_change(router, "routing priorities"):
        try:
            yield
        finally:
            with allure.step("Restore the original uplink priorities"):
                cleanup_priorities(router, original)


@pytest.fixture
def ap_traffic(router):
    prepare_traffic(router, "ap_receiver")


@pytest.fixture
def dual_wan_traffic(router):
    prepare_traffic(router, "ap_receiver", require_both_wans=True)


@pytest.fixture
def firmware_releases(bench_profile):
    profile, config = bench_profile
    update = config.get("firmware_update")
    if not update:
        pytest.skip("Bench unavailable — firmware update releases are not configured")
    starting_dir = profile.parent / update["starting_release_directory"]
    target_dir = profile.parent / update["target_release_directory"]
    if not all((directory / filename).is_file()
               for directory in (starting_dir, target_dir)
               for filename in ("build-manifest.json", "firmware-update.bin")):
        pytest.skip("Bench unavailable — release A or B is missing its firmware package or build manifest")
    expected = read_reference(profile, config)
    starting_hash = expected.get("update_package_sha256")
    if not starting_hash:
        pytest.skip("Bench unavailable — the expected DUT state does not identify the release A update package")

    starting = FirmwareRelease.load(starting_dir)
    target = FirmwareRelease.load(target_dir)
    if starting.version != expected["firmware_version"] or starting.sha256 != starting_hash:
        raise ValueError("Release A does not match the commissioned firmware and update package")
    if target.uid != starting.uid or target.sha256 == starting.sha256:
        raise ValueError("Release B must be a different package for the same device as release A")
    return starting, target


@pytest.fixture
@allure.title("Restore the commissioned firmware after an update trial")
def firmware_update(firmware_releases, router):
    starting, target = firmware_releases
    # The firmware status check observes the upload without parallel settings polls.
    router.observer.close()
    update = FirmwareUpdate(router, starting, target)
    update.check_device()
    attach_observation("Firmware packages", {
        "starting": {"version": starting.version, "package_sha256": starting.sha256},
        "target": {"version": target.version, "package_sha256": target.sha256},
        "starting_bank": update.starting_bank,
    })
    with commissioned_change(router, "firmware update", active_bank=update.starting_bank,
                             firmware_version=starting.version, update_package_sha256=starting.sha256):
        try:
            yield update
        finally:
            with allure.step("Restore and verify the commissioned firmware"):
                update.restore()


@pytest.fixture
@allure.title("Preserve the commissioned image and flash the checked release")
def factory_release(router):
    spec = equipment(router, "factory", "factory management path, backup, flash and restore equipment",
                     "backup", "flash", "restore", "management", "defaults", "partition_sha256",
                     "peer", "positive_name", "positive_address")
    prepare_dns_endpoints(router)
    router.web_ui.diagnostics.open()
    router.commissioned_device_id = router.web_ui.diagnostics.read_device_id()
    backup = json.loads(run_equipment(spec["backup"], timeout=900))
    path = Path(backup["path"])
    with path.open("rb") as image:
        backup_digest = hashlib.file_digest(image, "sha256").hexdigest()
    if not path.stat().st_size or backup_digest != backup["sha256"]:
        raise RuntimeError("The saved flash backup did not match its readback receipt")
    attach_observation("Preserved full flash backup", {"sha256": backup_digest, "bytes": path.stat().st_size})
    with commissioned_change(router, "factory release"):
        try:
            run_equipment(spec["flash"], timeout=900)
            if active_image_fingerprints(router.config) != spec["partition_sha256"]:
                raise RuntimeError("Flashed image readback differs from the release manifest")
            wait_for_management(router.management)
            router.web_ui.sign_in()
            yield spec
        finally:
            with allure.step("Restore and measure the commissioned image"):
                router.web_ui.shutdown()
                run_equipment(spec["restore"], timeout=900)
                wait_for_management(router.management, {"idle"})
                verify_expected_firmware(router)


@pytest.fixture
@allure.title("Isolate the Ethernet LAN and prepare its DHCP client")
def isolated_lan(router):
    description = "isolated Ethernet LAN, DHCP client and independent recovery path"
    if router.config.get("direct_ethernet"):
        description = "DHCP client control and independent recovery path for the direct Ethernet cable"
    spec = equipment(router, "wired_lan", description,
                     "isolate", "restore", "renew", "lease", "management", "lan_address", "netmask",
                     "pool_start", "pool_end", "dns")
    prepare_traffic(router, "wired_receiver")
    with commissioned_change(router, "isolated Ethernet LAN"):
        try:
            run_equipment(spec["isolate"])
            router.switch_management(dict(router.config, **spec["management"]))
            if router.management.status()["ethernet"]["address"] != router.management.ip:
                raise RuntimeError("The isolated wired bench requires Ethernet administration")
            router.web_ui.sign_in()
            yield spec
        finally:
            with allure.step("Restore the original Ethernet role and management path"):
                router.web_ui.shutdown()
                run_equipment(spec["restore"], timeout=900)


@pytest.fixture
@allure.title("Prepare independent cable control and both WAN links")
def controlled_cable(router):
    spec = equipment(router, "cable", "independent cable actuator and observation path",
                     "disconnect", "reconnect", "link_state", "observation_management")
    prepare_traffic(router, "ap_receiver", require_both_wans=True)
    require_ethernet_preference(router)
    router.switch_management(dict(router.config, **spec["observation_management"]))
    router.web_ui.sign_in()
    with commissioned_change(router, "Ethernet cable"):
        try:
            yield spec
        finally:
            with allure.step("Reconnect the Ethernet cable"):
                run_equipment(spec["reconnect"])


@pytest.fixture
def webui(router):
    return router.web_ui


@pytest.fixture
def client(router):
    return NetworkClient(router)


@pytest.fixture
def receiver(router):
    return router.receiver
