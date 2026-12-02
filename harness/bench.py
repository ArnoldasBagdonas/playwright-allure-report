"""Bench evidence, Allure journey steps and equipment commands."""
from contextlib import contextmanager
from datetime import datetime, timezone
from html import escape
import json
import logging
from pathlib import Path
import subprocess
import threading
import time

import allure


class RunEvidence:
    def __init__(self, path, scope):
        self.path = path
        self.scope = scope
        self.lock = threading.Lock()
        self.start = time.monotonic()
        self.case = "setup"
        self.nodeid = None

    def log(self, event, **fields):
        with self.lock, self.path.open("a") as f:
            row = dict(t=round(time.monotonic() - self.start, 3),
                       utc=datetime.now(timezone.utc).isoformat(), scope=self.scope,
                       case=self.case, event=event, **fields)
            if self.nodeid is not None:
                row.setdefault("nodeid", self.nodeid)
            f.write(json.dumps(row) + "\n")


def run_equipment(argv, *, timeout=180):
    if not isinstance(argv, list) or not argv or not all(isinstance(v, str) for v in argv):
        raise ValueError("A bench equipment command must be a nonempty argument list")
    return subprocess.run(argv, check=True, timeout=timeout, capture_output=True, text=True).stdout


def attach_observation(name, fields):
    allure.attach(json.dumps(fields, indent=2), name=name, attachment_type=allure.attachment_type.JSON)


def scenario_text(test_file):
    root = Path(__file__).resolve().parents[1]
    relative = Path(test_file).resolve().relative_to(root / "router_tests")
    return (root / "docs" / relative.with_suffix(".md")).read_text()


def journey_story(test_file):
    def decorate(test):
        test = allure.parent_suite("EDGE Router")(test)
        test = allure.suite("User journeys")(test)
        return allure.description(scenario_text(test_file))(test)
    return decorate


@contextmanager
def step(action, *, expected):
    logging.getLogger(__name__).info("%s — %s", action, expected)
    with allure.step(action):
        allure.attach(f"<strong>Expected.</strong> {escape(expected)}", name="Expected outcome",
                      attachment_type=allure.attachment_type.HTML)
        yield
