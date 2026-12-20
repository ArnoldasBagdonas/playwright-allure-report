import base64
import hashlib
import json
import xml.etree.ElementTree as ET

import pytest

from scripts.harness.report import build_report, load_run


def write_run_bundle(root, scope, events, outcome=None):
    root.mkdir()
    (root / "run.json").write_text(json.dumps(dict(scope=scope, exitstatus=int(bool(outcome)))))
    events_text = "".join(json.dumps(dict(case="test_bench", scope=scope, t=index, **e)) + "\n"
                          for index, e in enumerate(events))
    (root / "events.jsonl").write_text(events_text)
    suite = ET.Element("testsuite")
    case = ET.SubElement(suite, "testcase", classname="tests.test_01_bench", name="test_bench", time="2")
    if outcome:
        tag, message = outcome
        ET.SubElement(case, tag, message=message)
    ET.ElementTree(suite).write(root / "junit.xml")
    return root


def test_independent_scopes_and_verified_provenance(tmp_path):
    # Arrange two different executions of the same test.
    wired = write_run_bundle(tmp_path / "wire", "management", [dict(event="firmware", bank="A", version="<rev>")])
    peer = write_run_bundle(tmp_path / "peer", "physical", [dict(event="blocked", reason="AP client missing")],
                  ("error", "Physical preflight blocked"))
    identity = tmp_path / "identity.json"
    identity.write_text(json.dumps({"raw_evidence_sha256": {"management": hashlib.sha256(
        (wired / "events.jsonl").read_bytes()).hexdigest()}, "configured_confirmation_seconds": 600}))

    # Act. Repeating an input must not count the same execution twice.
    html = build_report([wired, peer, wired], tmp_path / "combined.html", verified_summaries=[identity]).read_text()

    # Assert. The operator can see the blocker alongside the measured management result.
    assert html.count('class="run"') == 2
    assert "AP client missing" in html
    assert "600 s" in html
    assert "&lt;rev&gt;" in html
    assert load_run(wired).verdict == "Passed"
    assert load_run(peer).verdict == "Blocked"
    original = json.loads(identity.read_text())
    identity.write_text(json.dumps(dict(original, junit_sha256={"management": "0" * 64})))
    with pytest.raises(ValueError, match="JUnit digest mismatch"):
        build_report([wired], tmp_path / "altered.html", verified_summaries=[identity])
    identity.write_text(json.dumps(original))
    with pytest.raises(ValueError, match="matches no selected"):
        build_report([peer], tmp_path / "unrelated.html", verified_summaries=[identity])


def test_images_are_embedded_only_from_the_run(tmp_path):
    png = b"\x89PNG\r\n\x1a\n" + b"inside"
    events = [dict(event="screenshot", label="Draft <B>", component="DNS record", path=path)
              for path in ("screenshots/0001.png", "screenshots/outside.png", "../outside.png")]
    events.append(dict(event="screenshot", label="Changed image", component="DNS record",
                       path="screenshots/0001.png", sha256="0" * 64))
    events.append(dict(event="screenshot", label="Draft B", component="Draft controls", path="screenshots/0002.png"))
    run = write_run_bundle(tmp_path / "run", "management", events)
    (run / "screenshots").mkdir()
    (run / "screenshots/0001.png").write_bytes(png)
    buttons = b"\x89PNG\r\n\x1a\nbuttons"
    (run / "screenshots/0002.png").write_bytes(buttons)
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"\x89PNG\r\n\x1a\nprivate")
    (run / "screenshots/outside.png").symlink_to(outside)

    html = build_report([run], tmp_path / "report.html").read_text()
    summary = build_report([run], tmp_path / "summary.html", portfolio=True).read_text()

    assert html.count("data:image/png;base64,") == 2
    assert base64.b64encode(png).decode() in html
    assert "Draft &lt;B&gt;" in html
    assert html.count("PNG missing or invalid") == 2
    assert "PNG digest mismatch" in html
    assert summary.count("data:image/png;base64,") == 1
    assert base64.b64encode(buttons).decode() in summary
    assert base64.b64encode(png).decode() not in summary


def test_interrupted_run_retains_available_case_evidence(tmp_path):
    path = write_run_bundle(tmp_path / "run", "management", [dict(event="runtime_dns", label="A")])
    (path / "junit.xml").unlink()
    (path / "run.json").write_text('{"scope":"management","exitstatus":null}')
    with (path / "events.jsonl").open("a") as log:
        log.write('{"partial"')

    run = load_run(path)
    html = build_report([path], tmp_path / "partial.html").read_text()

    assert run.verdict == "Incomplete"
    assert run.cases[0]["verdict"] == "Incomplete"
    assert "Running DNS table · A" in html


def test_teardown_error_is_visible_despite_successful_call(tmp_path):
    run = write_run_bundle(tmp_path / "run", "management", [dict(event="pytest_result", verdict="passed")],
                 ("error", "Restore digest mismatch"))

    result = load_run(run)

    assert result.verdict == "Failed"
    assert result.cases[0]["message"] == "Restore digest mismatch"


def test_recovery_before_case_does_not_certify_final_cleanup(tmp_path):
    # Arrange. This session recovered a previous run and then failed its own cleanup.
    run = write_run_bundle(tmp_path / "run", "management", [dict(event="restored", all_public_settings_match=True)],
                 ("error", "Cleanup failed"))

    # Act. The earlier restore is attributed to test_bench rather than suite cleanup.
    html = build_report([run], tmp_path / "failed.html").read_text()

    assert "Settings restoration</dt><dd>Unrecorded" in html


def test_new_bundle_owns_its_junit_even_when_parent_has_another(tmp_path):
    # Arrange. A stale external JUnit path shares the parent of a new run.
    path = write_run_bundle(tmp_path / "new-run", "management", [dict(event="runtime_dns", label="A")])
    (tmp_path / "junit.xml").write_text('<testsuite><testcase name="unrelated"><failure/></testcase></testsuite>')

    run = load_run(tmp_path)

    assert run.path == path
    assert run.cases[0]["name"] == "test_bench"
    assert run.verdict == "Passed"


def test_two_executions_of_one_scope_keep_their_measurements(tmp_path):
    # Arrange. A regression and its rerun have different start times and event logs.
    runs = []
    hashes = {}
    for index in (1, 2):
        when = f"2026-11-30T05:00:0{index}+00:00"
        run = write_run_bundle(tmp_path / str(index), "management", [dict(event="runtime_dns", label=str(index))])
        (run / "run.json").write_text(json.dumps(dict(started_utc=when, scope="management", exitstatus=0)))
        hashes[when] = hashlib.sha256((run / "events.jsonl").read_bytes()).hexdigest()
        runs.append(run)
    measurement = tmp_path / "measurements.json"
    measurement.write_text(json.dumps(dict(raw_evidence_sha256=hashes, configured_confirmation_seconds=600)))

    # Act and assert. The archived timeout is attached independently to both matching runs.
    html = build_report(runs, tmp_path / "report.html", verified_summaries=[measurement]).read_text()
    assert html.count("600 s") == 2
