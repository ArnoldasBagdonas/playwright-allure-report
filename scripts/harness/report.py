"""Merge pytest bundles into a self-contained HTML report. Runs entirely offline."""
import argparse
import base64
import hashlib
import json
import os
import re
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from html import escape
from pathlib import Path

from .report_style import IMAGE_VIEWER, STYLE

TITLES = {
    "test_bench": "Bench preflight",
    "test_edit_and_discard": "Edit and discard",
    "test_save_and_confirm": "Save and confirm",
    "test_save_and_revert": "Explicit revert",
    "test_save_and_walk_away": "Walk away",
}


def safe(value):
    return escape(str(value), quote=True)


def badge(verdict):
    return f'<span class="badge {safe(verdict.lower())}">{safe(verdict)}</span>'


@dataclass
class Run:
    path: Path
    junit: Path
    meta: dict
    events: list
    cases: list
    scope: str
    verdict: str

    def first(self, event):
        return next((r for r in self.events if r["event"] == event), {})


def load_run(directory):
    path = Path(directory).resolve()
    xml = path / "junit.xml"
    # Older runs stored JUnit beside the timestamped events directory. Pair them
    # only if the relationship is unambiguous. Never borrow a different run's verdicts.
    if not (path / "events.jsonl").is_file() and not (path / "run.json").is_file() and xml.exists():
        choices = list(path.glob("*/events.jsonl"))
        if len(choices) > 1:
            raise ValueError(f"Multiple event logs share one JUnit file in {path}")
        if choices:
            path = choices[0].parent
            if (path / "run.json").is_file() or (path / "junit.xml").is_file():
                xml = path / "junit.xml"
    elif not xml.exists() and not (path / "run.json").exists() and (path.parent / "junit.xml").exists():
        if list(path.parent.glob("*/events.jsonl")) == [path / "events.jsonl"]:
            xml = path.parent / "junit.xml"
    log = path / "events.jsonl"
    if not log.is_file():
        log = path / "observations" / "events.jsonl"
    metadata = path / "run.json"
    if not any(p.is_file() for p in (xml, log, metadata)):
        raise ValueError(f"No pytest run bundle at {path}")
    events = []
    if log.exists():
        lines = log.read_text().splitlines(keepends=True)
        for i, line in enumerate(lines):
            if line.strip():
                try:
                    events.append(json.loads(line))
                except ValueError:
                    if i != len(lines) - 1 or line.endswith("\n"):
                        raise
                    # An interrupted writer may have left its last observation incomplete.
    meta = json.loads(metadata.read_text()) if metadata.exists() else {}
    if events:
        meta.setdefault("started_utc", events[0].get("utc"))
    scope = meta.get("scope") or next((e["scope"] for e in events if e.get("scope")), "unknown")
    blocked = next((e["reason"] for e in events if e["event"] == "blocked"), None)
    cases = []
    if xml.exists():
        root = ET.parse(xml).getroot()
        suites = list(root.iter("testsuite"))
        if len(suites) == 1 and suites[0].get("time") is not None:
            meta["pytest_seconds"] = float(suites[0].get("time"))
        for case in root.iter("testcase"):
            verdict, message = "Passed", ""
            for tag, outcome in (("error", "Error"), ("failure", "Failed"), ("skipped", "Skipped")):
                problem = case.find(tag)
                if problem is not None:
                    verdict = outcome
                    message = problem.get("message", "") or (problem.text or "").strip().split("\n")[0]
                    if blocked and tag == "error" and "Physical preflight blocked" in message:
                        verdict, message = "Blocked", blocked
                    break
            cases.append(dict(name=case.get("name", ""), suite=case.get("classname", ""), verdict=verdict,
                              message=message, duration=float(case.get("time", 0))))
    if not xml.exists():
        names = dict.fromkeys(e["case"] for e in events if e.get("case") not in (None, "setup", "cleanup"))
        cases.extend(dict(name=name, suite="", verdict="Incomplete", message="JUnit result unavailable", duration=None)
                     for name in names)
    if cases and all(c["suite"].startswith("tests.unit.") for c in cases):
        scope = "unit"
    elif cases and all(c["suite"].startswith("tests.browser.") for c in cases):
        scope = "browser"
    elif cases and all(c["suite"].startswith(("scripts.harness_tests.", "harness_tests.", "tests.unit.", "tests.browser.")) for c in cases):
        scope = "offline"
    outcomes = {case["verdict"] for case in cases}
    receipt_cases = {e.get("case") for e in events if e["event"] == "client_https"}
    abnormal_exit = meta.get("exitstatus") in (3, 4) or (meta.get("exitstatus") == 1 and "Blocked" not in outcomes)
    if outcomes & {"Failed", "Error"} or abnormal_exit:
        verdict = "Failed"
    elif not xml.exists() or not cases or (metadata.exists() and meta.get("exitstatus") not in (0, 1)):
        verdict = "Incomplete"
    elif "Blocked" in outcomes:
        verdict = "Blocked"
    elif scope == "physical" and any(
        c["name"] in TITLES and c["verdict"] == "Passed" and c["name"] not in receipt_cases for c in cases
    ):
        verdict = "Incomplete"
    elif outcomes == {"Skipped"}:
        verdict = "Skipped"
    else:
        verdict = "Passed"
    return Run(path, xml, meta, events, cases, scope, verdict)


def milestones(events, portfolio=False):
    """Keep state changes, transport interruptions and the last positive countdown sample."""
    last_state = None
    final_tick = None
    timeline = []
    for e in events:
        kind = e["event"]
        if kind == "status":
            state = e.get("state", "unreachable")
            if state == "awaiting_confirmation" and e["confirm_remaining"] > 0:
                final_tick = e
            if state != last_state:
                detail = {"unreachable": "Observer lost contact", "idle": "Router idle",
                          "queued": "Settings queued", "awaiting_confirmation": "Trial awaiting a decision"}
                timeline.append((e["t"], detail.get(state, state)))
            last_state = state
        elif kind == "automatic_rollback":
            if final_tick:
                timeline.append((final_tick["t"], f'Last observed countdown · {final_tick["confirm_remaining"]} s'))
            timeline.append((e["t"], "Observer verified automatic rollback"))
        elif kind == "visual_comparison":
            changed = e.get("changed_pixels")
            result = (f"{changed} changed pixels" if changed is not None else
                      "reference unavailable" if e["reference_requested"] else "capture only")
            timeline.append((e["t"], f'{e["label"]} · {result}'))
        elif kind == "browser_closed":
            timeline.append((e["t"], "Operator browser closed" if e.get("browser_process_closed") else "Operator session closed"))
        elif kind == "revert_submission":
            timeline.append((e["t"], f'Revert POST · {e["acknowledgement"]}'))
        elif kind == "confirmation":
            timeline.append((e["t"], "Device acknowledged persistent settings"))
        elif kind == "independent_reboot":
            timeline.append((e["t"], "Independent USB reboot verified"))
        elif kind == "runtime_dns":
            timeline.append((e["t"], f'Running DNS table · {e["label"]}'))
        elif kind == "client_https":
            message = f'Physical client reached HTTPS endpoint {e["label"]}'
            if not portfolio:
                message += f' · DNS {e["dns_answer"]} · egress {e["egress"]} · receipt {e["nonce"]}'
            timeline.append((e["t"], message))
        elif kind == "sampling_complete":
            timeline.append((e["t"], f'{e["samples"]} successful background samples'))
    return sorted(timeline)


def image_file(run, relative):
    if not re.fullmatch(r"screenshots/(?:[\w-]+/)?[\w.-]+\.png", relative):
        return None
    image = (run.path / relative).resolve()
    if image.is_relative_to(run.path / "screenshots") and image.is_file():
        return image
    return None


def gallery(run, events, portfolio):
    figures = []
    for e in events:
        if e["event"] not in ("screenshot", "screenshot_unavailable"):
            continue
        if portfolio and e["component"] not in {"Draft controls", "Trial controls", "Full page (private values masked)"}:
            continue
        caption = f'{e["label"]} · {e["component"]}'
        # Even for imported bundles, embed only PNGs inside the bundle's screenshot directory.
        image_path = image_file(run, e.get("path", ""))
        picture = None
        reason = e.get("reason", "PNG missing or invalid")
        if image_path is not None:
            data = image_path.read_bytes()
            if "sha256" in e and hashlib.sha256(data).hexdigest() != e["sha256"]:
                reason = "PNG digest mismatch"
            elif data.startswith(b"\x89PNG\r\n\x1a\n"):
                picture = base64.b64encode(data).decode("ascii")
        if picture:
            figures.append(f'<figure><figcaption>{safe(caption)} <time>+{e["t"]:.1f} s</time></figcaption>'
                           f'<button type="button" class="zoom" aria-label="Enlarge {safe(caption)}">'
                           f'<img loading="lazy" alt="{safe(caption)}" src="data:image/png;base64,{picture}"></button></figure>')
        else:
            figures.append(f'<p class="missing">{safe(caption)} · {safe(reason)}</p>')
    return '<div class="gallery">' + "".join(figures) + '</div>' if figures else ""


def render_case(run, case, portfolio):
    # Old logs have only the pytest function name. Prefer node identity when present.
    unique = sum(c["name"] == case["name"] for c in run.cases) == 1
    records = []
    for event in run.events:
        if case["suite"] and event.get("nodeid"):
            file, _, node = event["nodeid"].partition("::")
            key = file.removesuffix(".py").replace("/", ".") + "." + node.replace("::", ".")
            if key == case["suite"] + "." + case["name"]:
                records.append(event)
        elif unique and event.get("case") == case["name"]:
            records.append(event)
    title = TITLES.get(case["name"], case["name"])
    inner = []
    if case["message"] and (not portfolio or case["verdict"] == "Blocked"):
        inner.append(f'<p class="diagnostic">{safe(case["message"][:1600])}</p>')
    rollback = next((e for e in records if e["event"] == "automatic_rollback"), None)
    if rollback:
        inner.append('<dl class="measurements">'
                     f'<div><dt>Reboot relative to deadline</dt><dd>{rollback["reboot_offset_seconds"]:+.2f} s</dd></div>'
                     f'<div><dt>HTTPS recovery after deadline</dt><dd>{rollback["https_recovery_seconds"]:.2f} s</dd></div></dl>')
    comparisons = [event for event in records if event["event"] == "visual_comparison"]
    if comparisons:
        rows = []
        for comparison in comparisons:
            pixels = comparison.get("changed_pixels")
            outcome = (f"{pixels:,} changed pixels" if pixels is not None else
                       "Missing reference" if comparison["reference_requested"] else "Capture only")
            rows.append(f'<li>{safe(comparison["label"])} · <strong>{safe(outcome)}</strong></li>')
        inner.append('<h3>Full-page comparison</h3><ul>' + "".join(rows) + '</ul>')
    inner.append(gallery(run, records, portfolio))
    points = milestones(records, portfolio)
    if points:
        items = "".join(f'<li><time>+{t:,.1f} s</time><span>{safe(message)}</span></li>' for t, message in points)
        inner.append('<details class="timeline"><summary>Device and client timeline</summary>'
                     f'<ol>{items}</ol></details>')
    duration = f'{case["duration"]:.1f} s' if case["duration"] is not None else "—"
    expanded = " open" if case["verdict"] in ("Blocked", "Error", "Failed") or rollback else ""
    return (f'<details class="case"{expanded}><summary><span class="name">{safe(title)}</span>'
            f'<span class="duration">{duration}</span>{badge(case["verdict"])}</summary>'
            f'<div class="casebody">{"".join(inner) if any(inner) else "<p>JUnit verdict only.</p>"}</div></details>')


def render_run(run, index, portfolio):
    when = run.meta.get("started_utc") or run.path.name
    firmware = run.first("firmware")
    facts = [("Started (UTC)", when.replace("T", " ").split(".")[0]),
             ("Test revision", run.meta.get("revision") or "Unrecorded")]
    if "pytest_seconds" in run.meta:
        minutes, seconds = divmod(round(run.meta["pytest_seconds"]), 60)
        facts.append(("Duration", f"{minutes} min {seconds:02d} s"))
    if firmware:
        facts.append(("Firmware", f'Bank {firmware["bank"]} · {firmware["version"]}'))
    if run.scope in ("management", "physical"):
        blocked = run.first("blocked")
        receipts = sum(e["event"] == "client_https" for e in run.events)
        traffic = f"{receipts} recorded HTTPS receipts" if receipts else "Unverified"
        facts.append(("AP client", blocked.get("reason") or traffic))
        # Recovery at the start of a later run cannot certify that run's teardown.
        restored = any(e["event"] == "restored" and e.get("case") == "cleanup"
                       and e.get("all_public_settings_match") for e in run.events)
        restoration = "Verified" if restored else "Unrecorded"
        if blocked and not run.first("trial") and not restored:
            restoration = "Preflight stopped before the scenarios"
        facts.append(("Settings restoration", restoration))
    bench_details = []
    path, login = run.first("management_path"), run.first("real_browser_login")
    if path:
        bench_details.append(("Management path", path["link"]))
    if login.get("trust"):
        bench_details.append(("Browser trust", login["trust"].replace("_", " ")))
    if run.first("hotspot_association").get("matched_wifi_wan"):
        bench_details.append(("Host hotspot", "Associated station matched the router Wi-Fi WAN"))
    endpoints = run.first("endpoint_self_checks")
    if endpoints:
        bench_details.append(("HTTPS responders checked from runner", ", ".join(endpoints["labels"])))
    captures = [e for e in run.events if e["event"] == "screenshot"]
    missing = sum(e["event"] == "screenshot_unavailable" for e in run.events)
    if captures or missing:
        bench_details.append(("Component evidence", f"{len(captures)} captures recorded · {missing} unavailable"))
    verified = run.meta.get("verified", {})
    if not run.meta.get("revision") and verified.get("source_trees", {}).get("tests"):
        facts.append(("Recorded test source tree", verified["source_trees"]["tests"]))
    browser = run.first("browser_environment")
    if browser:
        viewport = browser["viewport"]
        bench_details.append(("Renderer", f'Chromium {browser["chromium"]} · {browser["platform"]}'))
        bench_details.append(("CSS viewport", f'{viewport["width"]} × {viewport["height"]} · scale {browser["scale"]}'))
    reference_run = run.first("visual_comparison").get("reference_run")
    if reference_run:
        bench_details.append(("Visual reference run (UTC)", reference_run))
    baseline = run.first("baseline")
    if baseline:
        bench_details.append(("Commissioned configuration", baseline["name"]))
        bench_details.append(("Reference public settings SHA-256", baseline["settings_sha256"]))
    hashes = run.first("image_readback").get("partition_sha256") or verified.get("firmware", {}).get(
        "observed_partition_sha256", {})
    for name, fingerprint in hashes.items():
        bench_details.append((f"{name} partition SHA-256", fingerprint))
    if verified.get("configured_confirmation_seconds"):
        facts.append(("Configured trial", f'{verified["configured_confirmation_seconds"]} s'))
    fields = "".join(f'<div><dt>{safe(k)}</dt><dd>{safe(v)}</dd></div>' for k, v in facts)
    environment = ""
    if bench_details:
        details = "".join(f'<div><dt>{safe(k)}</dt><dd>{safe(v)}</dd></div>' for k, v in bench_details)
        environment = f'<details class="environment"><summary>Bench evidence</summary><dl class="facts">{details}</dl></details>'
    units = [c for c in run.cases if c["suite"].startswith("tests.unit.")]
    cases = "".join(render_case(run, c, portfolio) for c in run.cases if c not in units)
    if units:
        checks = "".join(render_case(run, c, portfolio) for c in units)
        cases += f'<details class="units"><summary>Unit checks ({len(units)})</summary>{checks}</details>'
    return (f'<section id="run-{index}" class="run"><header><h2>{safe(run.scope.title())} run</h2>'
            f'{badge(run.verdict)}</header><dl class="facts">{fields}</dl>{environment}{cases or "<p>No finalized JUnit cases.</p>"}</section>')


def build_report(directories, output, *, portfolio=False, verified_summaries=()):
    runs, seen = [], set()
    for directory in directories:
        run = load_run(directory)
        if run.path not in seen:
            runs.append(run)
            seen.add(run.path)
    output = Path(output)
    if output.suffix.lower() not in {".htm", ".html"}:
        raise ValueError("Choose an HTML output filename")
    if not runs:
        raise ValueError("Select at least one run directory")
    for summary_path in verified_summaries:
        summary = json.loads(Path(summary_path).read_text())
        matched = False
        for run in runs:
            log = run.path / "events.jsonl"
            if not log.is_file():
                log = run.path / "observations" / "events.jsonl"
            # Timestamps distinguish a failed run from a retry performed in the same scope.
            # Earlier archived summaries keyed one run per scope.
            fingerprints = summary.get("raw_evidence_sha256", {})
            started = run.meta.get("started_utc")
            key = started if started in fingerprints else run.scope
            expected = fingerprints.get(key)
            if expected and log.is_file() and hashlib.sha256(log.read_bytes()).hexdigest() == expected:
                junit_hash = summary.get("junit_sha256", {}).get(key)
                if junit_hash and hashlib.sha256(run.junit.read_bytes()).hexdigest() != junit_hash:
                    raise ValueError(f"JUnit digest mismatch in {run.path}")
                for filename, fingerprint in summary.get("screenshot_sha256", {}).get(key, {}).items():
                    image = image_file(run, filename)
                    if image is None or hashlib.sha256(image.read_bytes()).hexdigest() != fingerprint:
                        raise ValueError(f"Archived screenshot mismatch in {run.path}: {filename}")
                run.meta["verified"] = summary
                matched = True
        if not matched:
            raise ValueError(f"Verified summary matches no selected event log: {summary_path}")
    runs.sort(key=lambda run: run.meta.get("started_utc") or run.path.name, reverse=True)
    counts = Counter(case["verdict"] for run in runs for case in run.cases)
    metrics = [("Runs", len(runs)), ("Passed", counts["Passed"]),
               ("Failed / error", counts["Failed"] + counts["Error"]), ("Blocked", counts["Blocked"]),
               ("Skipped", counts["Skipped"])]
    if counts["Incomplete"]:
        metrics.append(("Incomplete", counts["Incomplete"]))
    totals = "".join(f'<div><dt>{safe(k)}</dt><dd>{v}</dd></div>' for k, v in metrics)
    sections = "".join(render_run(run, i, portfolio) for i, run in enumerate(runs, 1))
    nav = "".join(f'<a href="#run-{i}">{safe(r.scope.title())} · {safe((r.meta.get("started_utc") or r.path.name)[:16].replace("T"," "))} UTC</a>'
                  for i, r in enumerate(runs, 1))
    navigation = f'<nav aria-label="Runs">{nav}</nav>' if len(runs) > 1 else ""
    page = (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" '
            f'content="width=device-width,initial-scale=1"><title>EDGE Router End-to-End testing report</title><style>{STYLE}</style>'
            f'</head><body><main><h1>EDGE Router End-to-End testing report</h1><dl class="totals">{totals}</dl>'
            f"{navigation}{sections}</main>{IMAGE_VIEWER}</body></html>")
    output.parent.mkdir(parents=True, exist_ok=True)
    # A failed merge must leave the previous complete report readable.
    with tempfile.NamedTemporaryFile("w", dir=output.parent, delete=False, encoding="utf-8") as temp:
        try:
            temp.write(page)
            temp.flush()
            os.replace(temp.name, output)
        finally:
            Path(temp.name).unlink(missing_ok=True)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+")
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--portfolio", action="store_true", help="Keep decision-control images and omit DNS crops, raw receipt details and failure text")
    parser.add_argument("--verified-summary", type=Path, action="append", default=[],
                        help="Attach measured image identity to runs matching the summary's evidence hashes")
    args = parser.parse_args()
    try:
        print(build_report(args.runs, args.output, portfolio=args.portfolio, verified_summaries=args.verified_summary))
    except (ValueError, OSError, ET.ParseError) as error:
        parser.exit(2, f"Cannot build report: {error}\n")


if __name__ == "__main__":
    main()
