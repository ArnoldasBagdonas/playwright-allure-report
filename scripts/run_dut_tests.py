"""Run pytest once, retain its console log, then publish the offline EDGE Router report."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from uuid import uuid4

from .harness.baseline import BenchBlocked, DEFAULT_BENCH_PROFILE, check_bench

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "results"
REPORT_TITLE = "EDGE Router End-to-End testing report"
FAILURE_DEMO = "dut_tests/examples/test_missed_dns_confirmation.py"


def attach_session_log(results, log):
    # Allure can reference one attachment from several tests. Keep the report portable.
    files = sorted(results.glob("*-result.json"))
    if not files:
        return
    attachment = f"{uuid4()}-attachment.txt"
    shutil.copyfile(log, results / attachment)
    for result_file in files:
        case = json.loads(result_file.read_text())
        case.setdefault("attachments", []).append({
            "name": "Complete pytest session log", "type": "text/plain", "source": attachment,
        })
        result_file.write_text(json.dumps(case, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--clean", action="store_true")
    actions.add_argument("--failure-demo", action="store_true", help="Report only the deliberate DNS failure example")
    args = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    # The lock lives outside the report tree so cleaning cannot unlink an active lock.
    with (OUTPUT / ".journey-reports.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("A report or cleanup is already running in this checkout.", file=sys.stderr)
            return 2
        return run_or_clean(args.clean, failure_demo=args.failure_demo)


def dut_targets(*, failure_demo=False):
    if failure_demo:
        return [FAILURE_DEMO]
    tests = sorted((ROOT / "dut_tests").glob("test_*.py"))
    if not tests:
        raise RuntimeError("No router journeys found")
    return [str(path) for path in tests]


def run_suite(run, targets, started, reference):
    results = run / "allure-results"
    results.mkdir()
    command = [sys.executable, "-m", "pytest", "-v", "-ra", "--show-capture=all",
               "--capture=tee-sys", "--log-cli-level=INFO", "--tb=short",
               *targets,
               "--alluredir", str(results), "--output-dir", str(run),
               "--bundle-started", started.isoformat()]
    if FAILURE_DEMO in targets:
        command.extend(["-m", "failure_demonstration"])
    if reference is not None:
        command.extend(["--visual-reference", str(reference)])
    with (run / "pytest.log").open("w") as log:
        with subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, errors="replace", bufsize=1) as proc:
            for line in proc.stdout:
                print(line, end="", flush=True)
                log.write(line)
                log.flush()
            status = proc.wait()
    attach_session_log(results, run / "pytest.log")
    if FAILURE_DEMO in targets:
        (results / "categories.json").write_text(json.dumps([{
            "name": "Intentional missed-confirmation demonstration", "matchedStatuses": ["failed"],
            "messageRegex": "(?s).*Missed confirmation demonstration.*"}]))
    return status


def json_attachments(item):
    for attachment in item.get("attachments", []):
        if attachment["type"] == "application/json":
            yield attachment
    for step in item.get("steps", []):
        yield from json_attachments(step)


def finish_evidence(run, started, status):
    results = run / "allure-results"
    observations = run / "observations"
    observations.mkdir()
    events = run / "events.jsonl"
    if events.is_file():
        events.rename(observations / events.name)
    verdicts = Counter()
    for path in sorted(results.glob("*-result.json")):
        case = json.loads(path.read_text())
        verdicts[case["status"]] += 1
        # The UUID distinguishes scopes and repeated cases with identical display names.
        title = re.sub(r"[^a-z0-9]+", "-", case["name"].lower()).strip("-")[:80]
        folder = observations / f"{title}-{path.name.removesuffix('-result.json')}"
        for index, attachment in enumerate(json_attachments(case), 1):
            folder.mkdir(exist_ok=True)
            label = re.sub(r"[^a-z0-9]+", "-", attachment["name"].lower()).strip("-")[:80]
            shutil.copyfile(results / attachment["source"], folder / f"{index:02d}-{label}.json")
    metadata = run / "run.json"
    # Preserve the log and an honest result even on failure before pytest initializes.
    info = json.loads(metadata.read_text()) if metadata.is_file() else {}
    info.update(started_utc=started.isoformat(), exitstatus=status, verdicts=dict(verdicts))
    info.setdefault("firmware", None)
    metadata.write_text(json.dumps(info, indent=2) + "\n")


def publish_report(run):
    # Allure owns its output directory. Generate separately from its input and the logs.
    with tempfile.TemporaryDirectory(dir=run) as temp:
        subprocess.run(["allure", "generate", "--single-file", str(run / "allure-results"),
                        "-o", temp, "--name", REPORT_TITLE], check=True)
        (Path(temp) / "index.html").replace(run / "index.html")


def clear_latest(run):
    if run.is_symlink():
        run.unlink()
    elif run.exists():
        shutil.rmtree(run)


def run_or_clean(clean, *, failure_demo=False):
    run = OUTPUT / "latest"
    if clean:
        clear_latest(run)
        print("Cleared results/latest")
        return 0

    try:
        check_bench(Path(os.getenv("EDGE_QA_PROFILE", DEFAULT_BENCH_PROFILE)))
    except BenchBlocked as blocked:
        print(blocked, file=sys.stderr)
        return 2

    if os.getenv("ROUTER_BROWSER") == "live":
        viewer = subprocess.run([str(ROOT / ".devcontainer/start-viewer.sh")], cwd=ROOT, check=False)
        if viewer.returncode:
            return viewer.returncode

    started = datetime.now(timezone.utc)
    snapshot = OUTPUT / started.strftime("%Y-%m-%dT%H-%M-%S.%fZ")
    if snapshot.exists():
        raise FileExistsError(snapshot)
    targets = dut_targets(failure_demo=failure_demo)
    selected = os.getenv("EDGE_QA_VISUAL_REFERENCE")
    reference = Path(selected).resolve() if selected else None
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUTPUT, prefix=".snapshot-") as temp:
        work = Path(temp)
        # A previous latest can be a comparison input. Save it before starting clean.
        if reference and reference.is_dir() and reference.is_relative_to(run.resolve()):
            reference = Path(shutil.copytree(reference, work / "reference"))
        clear_latest(run)
        run.mkdir(mode=0o700)
        status = run_suite(run, targets, started, reference)
        finish_evidence(run, started, status)
        publish_report(run)
        # Expose the timestamp only once the independently portable copy is complete.
        staged = work / "finished"
        shutil.copytree(run, staged)
        staged.rename(snapshot)
    host = Path(os.getenv("EDGE_QA_HOST_WORKSPACE", str(ROOT)))
    for label, path in (("Run snapshot", snapshot), ("pytest log", run / "pytest.log"),
                        (REPORT_TITLE, run / "index.html")):
        print(f"{label}: {(host / path.relative_to(ROOT)).as_uri()}", flush=True)
    return status


if __name__ == "__main__":
    sys.exit(main())
