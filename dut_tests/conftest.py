"""Expose the router journey fixtures and attach failure evidence."""
import json

import allure
import pytest

from scripts.harness.fixtures import (
    ap_traffic, bench_dns_endpoints, bench_scope, client, confirmed_dns_record, controlled_cable, dns_endpoints,
    dual_wan_traffic, ethernet_preferred, factory_release, firmware_releases, firmware_update, isolated_lan,
    receiver, router, webui, bench_profile,
)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    board = getattr(item, "journey_board", None)
    if board is not None and report.when == "call":
        allure.attach(json.dumps(board.observer.samples.copy(), indent=2),
                      name="Independent management timeline", attachment_type=allure.attachment_type.JSON)
    if board is not None and report.failed and report.when != "teardown":
        if board.web_ui.context is not None:
            try:
                board.web_ui.observer.capture_full_page("99.1", "Screen at failure")
            except Exception as error:
                board.evidence.log("failure_screen_unavailable", reason=type(error).__name__)
