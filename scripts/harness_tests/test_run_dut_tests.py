"""Report publication preserves a failed pytest run and only clears its own output."""
from datetime import datetime
import json
import sys
from unittest.mock import Mock


from scripts import run_dut_tests
from scripts.harness.baseline import lock_device


def test_failed_pytest_still_publishes_allure_and_keeps_log(tmp_path, monkeypatch, capsys):
    for folder in ("docs", "dut_tests", "bin"):
        (tmp_path / folder).mkdir()
    for number in range(1, 7):
        (tmp_path / "docs" / f"test_{number}.md").touch()
        (tmp_path / "dut_tests" / f"test_{number}.py").touch()
    python = tmp_path / "bin" / "test-python"
    python.write_text("#!/bin/sh\necho 'deliberately failed check'\nexit 1\n")
    python.chmod(0o755)
    allure = tmp_path / "bin" / "allure"
    allure.write_text('#!/bin/sh\nmkdir -p "$5"\nprintf "<html>report</html>" > "$5/index.html"\n')
    allure.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path / "bin") + ":/usr/bin:/bin")
    monkeypatch.setenv("EDGE_QA_HOST_WORKSPACE", str(tmp_path))
    monkeypatch.setattr(sys, "executable", str(python))
    monkeypatch.setattr(run_dut_tests, "ROOT", tmp_path)
    monkeypatch.setenv("EDGE_QA_PROFILE", str(tmp_path / "bench.json"))
    output = tmp_path / "results"
    monkeypatch.setattr(run_dut_tests, "OUTPUT", output)

    latest = output / "latest"
    stale = latest / "allure-results" / "previous-result.json"
    stale.parent.mkdir(parents=True)
    stale.touch()
    published_record = output / "2026-11-30-settings.json"
    published_record.write_text("previous research record")

    exit_status = run_dut_tests.run_or_clean(False)

    printed = capsys.readouterr().out.splitlines()
    assert exit_status == 1
    assert not stale.exists()
    assert run_dut_tests.FAILURE_DEMO not in run_dut_tests.dut_targets()
    assert run_dut_tests.dut_targets(failure_demo=True) == [run_dut_tests.FAILURE_DEMO]
    assert all("harness_tests" not in path for path in run_dut_tests.dut_targets())
    assert (latest / "pytest.log").read_text().strip() == "deliberately failed check"
    assert (latest / "index.html").is_file()
    assert printed[-1].endswith((latest / "index.html").as_uri())
    metadata = json.loads((latest / "run.json").read_text())
    started = datetime.fromisoformat(metadata["started_utc"])
    snapshot = output / started.strftime("%Y-%m-%dT%H-%M-%S.%fZ")
    assert snapshot.is_dir()
    assert not snapshot.is_symlink()
    assert (snapshot / "index.html").read_bytes() == (latest / "index.html").read_bytes()
    assert (snapshot / "run.json").read_bytes() == (latest / "run.json").read_bytes()
    assert run_dut_tests.run_or_clean(True) == 0
    assert not latest.exists()
    assert (snapshot / "pytest.log").read_text().strip() == "deliberately failed check"
    assert published_record.read_text() == "previous research record"


def test_replacing_latest_can_compare_with_its_previous_screenshots(tmp_path, monkeypatch):
    output = tmp_path / "results"
    selected = output / "latest" / "visual-candidates"
    selected.mkdir(parents=True)
    (selected / "dns.png").write_bytes(b"reviewed pixels")
    monkeypatch.setattr(run_dut_tests, "OUTPUT", output)
    monkeypatch.setattr(run_dut_tests, "ROOT", tmp_path)
    monkeypatch.setenv("EDGE_QA_PROFILE", str(tmp_path / "bench.json"))
    monkeypatch.setenv("EDGE_QA_VISUAL_REFERENCE", str(selected))
    monkeypatch.setenv("EDGE_QA_HOST_WORKSPACE", str(tmp_path))
    monkeypatch.setattr(run_dut_tests, "dut_targets", lambda **kwargs: [])
    observed = {}

    def record_inputs(run, targets, started, reference):
        observed["reference"] = (reference / "dns.png").read_bytes()
        observed["old_file_present"] = (selected / "dns.png").exists()
        (run / "allure-results").mkdir()
        return 0

    monkeypatch.setattr(run_dut_tests, "run_suite", record_inputs)
    monkeypatch.setattr(run_dut_tests, "publish_report", lambda run: (run / "index.html").touch())
    run_dut_tests.run_or_clean(False)
    assert observed["reference"] == b"reviewed pixels"
    assert observed["old_file_present"] is False


def test_full_session_log_is_available_from_each_allure_case(tmp_path):
    output = tmp_path / "allure-results"
    output.mkdir()
    log = tmp_path / "pytest.log"
    log.write_text("live console output")
    for number in (1, 2):
        (output / f"{number}-result.json").write_text(json.dumps({"name": f"Case {number}"}))

    run_dut_tests.attach_session_log(output, log)

    assert len(list(output.glob("*-attachment.txt"))) == 1
    for result_file in output.glob("*-result.json"):
        attachment = json.loads(result_file.read_text())["attachments"][0]
        assert attachment["name"] == "Complete pytest session log"
        assert attachment["type"] == "text/plain"
        assert (output / attachment["source"]).read_text() == "live console output"


def test_recovery_block_preserves_previous_report_without_starting_tests(tmp_path, monkeypatch, capsys):
    profile = tmp_path / "bench profile.json"
    config = {"certificate_name": "router.example", "state_dir": str(tmp_path)}
    profile.write_text(json.dumps(config))
    with lock_device(profile, config) as marker:
        marker.write_text(json.dumps({"operation": "routing priorities", "before": "commissioned"}))
    output = tmp_path / "results"
    latest = output / "latest"
    latest.mkdir(parents=True)
    report = latest / "index.html"
    report.write_text("last completed report")
    monkeypatch.setattr(run_dut_tests, "OUTPUT", output)
    monkeypatch.setenv("EDGE_QA_PROFILE", str(profile))
    monkeypatch.setenv("ROUTER_BROWSER", "live")
    start_viewer = Mock()
    run_tests = Mock()
    monkeypatch.setattr(run_dut_tests.subprocess, "run", start_viewer)
    monkeypatch.setattr(run_dut_tests, "run_suite", run_tests)

    status = run_dut_tests.run_or_clean(False)

    error = capsys.readouterr().err
    assert status != 0
    assert error.count("Bench recovery required") == 1
    assert str(marker) in error
    assert "make recover-bench EDGE_QA_PROFILE='" in error
    assert report.read_text() == "last completed report"
    assert list(output.iterdir()) == [latest]
    assert marker.exists()
    start_viewer.assert_not_called()
    run_tests.assert_not_called()
