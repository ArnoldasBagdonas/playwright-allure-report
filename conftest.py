"""Create one evidence bundle per pytest invocation and keep user-selected JUnit paths."""
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from scripts.harness.baseline import BenchBlocked, DEFAULT_BENCH_PROFILE, check_bench


def pytest_addoption(parser):
    parser.addoption("--router-scope", "--scope", dest="router_scope", choices=("management", "physical"),
                     help="Select live journeys by their requested bench scope")
    # Existing direct pytest commands may still pass this flag. All router journeys now emit Allure results.
    parser.addoption("--router-report", action="store_true", help="Compatibility flag for router report runs")
    parser.addoption("--chromium-executable", help="Optional Chromium executable for offline browser tests")
    parser.addoption("--bench", default=os.environ.get("EDGE_QA_PROFILE", str(DEFAULT_BENCH_PROFILE)))
    parser.addoption("--output-dir", default="results/manual")
    parser.addoption("--bundle-started", type=datetime.fromisoformat,
                     help="Write directly to --output-dir for the report run started at this ISO timestamp")
    parser.addoption("--visual-reference", type=Path, help="Compare checkpoints with this reviewed visual-candidates directory")
    parser.addoption("--bench-trace", action="store_true", help="Keep private post-login browser traces")


def resolve_test_selection(root, requested):
    dut = root / "dut_tests"
    offline = root / "scripts" / "harness_tests"
    for old, current in (("router_tests", dut), ("harness_tests", offline)):
        previous = root / old
        if requested.is_relative_to(previous):
            requested = current / requested.relative_to(previous)
            break
    old_root = root / "tests"
    if requested.is_relative_to(old_root) and requested.suffix == ".py":
        relative = requested.relative_to(old_root)
        requested = offline / requested.name if relative.parts[0] in {"unit", "browser"} else dut / relative
    if requested == offline / "test_journey_report.py":
        requested = offline / "test_run_dut_tests.py"
    return requested


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    # Previously saved Test Explorer node IDs can still select individual scenarios.
    for index, selection in enumerate(config.args):
        filename, separator, test_id = selection.partition("::")
        original = Path(filename).resolve()
        requested = resolve_test_selection(config.rootpath, original)
        if requested.is_file() or (requested != original and requested.is_dir()):
            config.args[index] = str(requested) + separator + test_id
    if config.option.collectonly or config.option.help or config.option.version:
        return
    bundle_started = config.getoption("--bundle-started")
    started = bundle_started or datetime.now(timezone.utc)
    run = Path(config.getoption("--output-dir")).resolve()
    if bundle_started is None:
        run = run / started.strftime("%Y%m%dT%H%M%S%fZ")
    run.mkdir(parents=True, mode=0o700, exist_ok=bundle_started is not None)
    revision = None
    if shutil.which("git"):
        revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=config.rootpath,
                                  text=True, capture_output=True).stdout.strip() or None
    config.edge_run = run
    config.edge_metadata = dict(started_utc=started.isoformat(), scope=config.getoption("router_scope"),
                                revision=revision or None, exitstatus=None)
    (run / "run.json").write_text(json.dumps(config.edge_metadata, indent=2))
    if not config.option.allure_report_dir:
        config.option.allure_report_dir = str(run / "allure-results")
    if not config.option.xmlpath:
        config.option.xmlpath = str(run / "junit.xml")


def pytest_collection_modifyitems(config, items):
    scope = config.getoption("router_scope")
    if scope is None:
        return
    selected, deselected = [], []
    for item in items:
        parameters = getattr(getattr(item, "callspec", None), "params", {})
        if "router" in item.fixturenames and parameters.get("bench_scope", "physical") != scope:
            deselected.append(item)
        else:
            selected.append(item)
    items[:] = selected
    config.hook.pytest_deselected(items=deselected)


@pytest.hookimpl(tryfirst=True)
def pytest_runtestloop(session):
    if not session.config.option.collectonly and any("router" in item.fixturenames for item in session.items):
        try:
            check_bench(Path(session.config.getoption("--bench")))
        except BenchBlocked as blocked:
            pytest.exit(str(blocked), returncode=pytest.ExitCode.USAGE_ERROR)


def pytest_collection_finish(session):
    metadata = getattr(session.config, "edge_metadata", None)
    if metadata is None:
        return
    scopes = {getattr(getattr(item, "callspec", None), "params", {}).get("bench_scope", "physical")
              for item in session.items if "router" in item.fixturenames}
    if any(item.get_closest_marker("simulated_forwarding") for item in session.items):
        scopes.add("simulated forwarding")
    if not scopes:
        return
    metadata["scope"] = next(iter(scopes)) if len(scopes) == 1 else "mixed"
    metadata["journey_scopes"] = sorted(scopes)
    results = Path(session.config.option.allure_report_dir)
    results.mkdir(parents=True, exist_ok=True)
    (results / "environment.properties").write_text(
        f"Test.revision={metadata['revision'] or 'unversioned'}\n"
        f"Requested.journey.scopes={', '.join(sorted(scopes))}\n"
        f"Started.UTC={metadata['started_utc']}\n")


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_sessionfinish(session, exitstatus):
    yield  # pytest's JUnit plugin must finish writing all teardown outcomes first.
    config = session.config
    run = getattr(config, "edge_run", None)
    if run is None:
        return
    junit = Path(os.path.expandvars(config.option.xmlpath)).expanduser().resolve()
    if junit != run / "junit.xml" and junit.is_file():
        shutil.copyfile(junit, run / "junit.xml")
    config.edge_metadata.update(exitstatus=int(exitstatus), finished_utc=datetime.now(timezone.utc).isoformat())
    (run / "run.json").write_text(json.dumps(config.edge_metadata, indent=2))
