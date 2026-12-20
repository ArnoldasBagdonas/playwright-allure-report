"""Positive loopback control for the HTTPS receiver and source-address observation."""
from contextlib import closing, ExitStack
from dataclasses import dataclass
import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import ssl
import subprocess
from tempfile import TemporaryDirectory
import threading

import allure
from playwright.sync_api import Page, expect, sync_playwright
import pytest

from scripts.harness.browser import launch_chromium
from scripts.harness.bench import attach_observation
from scripts.harness.receiver import ReadingHandler


@dataclass
class LocalForwarder:
    port: int
    trust: ssl.SSLContext
    source: str = "127.0.0.2"

    def apply_preference(self, uplink):
        self.source = {"Ethernet": "127.0.0.2", "Wi-Fi": "127.0.0.3"}[uplink]

    def send_request(self):
        request_id = secrets.token_hex(16)
        with closing(http.client.HTTPSConnection("127.0.0.1", self.port, context=self.trust,
                     source_address=(self.source, 0), timeout=5)) as connection:
            connection.request("GET", "/reading/" + request_id)
            response = connection.getresponse()
            return {"request_id": request_id, "status": response.status,
                    "receiver": json.loads(response.read())}


@pytest.fixture
@allure.title("Start a local browser, two simulated uplinks and a TLS receiver")
def local_bench(request):
    with ExitStack() as resources:
        private = Path(resources.enter_context(TemporaryDirectory()))
        cert, key = private / "server.pem", private / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert, key)
        server = resources.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), ReadingHandler))
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        resources.callback(worker.join)
        resources.callback(server.shutdown)
        forwarder = LocalForwarder(server.server_port, ssl.create_default_context(cafile=str(cert)))
        playwright = resources.enter_context(sync_playwright())
        browser = launch_chromium(playwright.chromium, executable_path=request.config.getoption("--chromium-executable"))
        resources.callback(browser.close)
        page = browser.new_page(viewport={"width": 1440, "height": 900}, offline=True)
        page.expose_function("applyPreference", forwarder.apply_preference)
        page.set_content(Path(__file__).with_name("uplinks.html").read_text())
        try:
            yield page, forwarder
        finally:
            with allure.step("Close Chromium and the loopback receiver and remove the temporary TLS key"):
                resources.close()


def capture(page: Page, caption: str):
    png = page.screenshot(full_page=True, animations="disabled", caret="hide")
    allure.attach(png, name=caption, attachment_type=allure.attachment_type.PNG)


@pytest.mark.simulated_forwarding
@allure.parent_suite("EDGE Router")
@allure.suite("Local forwarding control")
@allure.title("Prefer Wi-Fi and check which uplink delivers the request")
@allure.description(Path(__file__).with_suffix(".md").read_text())
def test_new_request_uses_preferred_wireless_uplink(local_bench):
    page, forwarder = local_bench
    status = page.get_by_role("status")
    with allure.step("1. Prefer Wi-Fi, apply the edit and send a fresh HTTPS request"):
        # Arrange. Confirm the starting path with an independent receiver.
        capture(page, "1.1  Ethernet preferred before editing")
        expect(status).to_have_text("Preferred uplink: Ethernet")
        initial = forwarder.send_request()
        attach_observation("Receiver receipt before the edit", initial)
        assert initial["status"] == 200
        assert initial["receiver"]["id"] == initial["request_id"]
        assert initial["receiver"]["source"] == "127.0.0.2"

        # Act. Apply the edit through the browser, then use a new connection.
        page.get_by_label("Ethernet metric").fill("20")
        page.get_by_label("Wi-Fi metric").fill("10")
        capture(page, "1.2  Wireless priority entered before applying")
        page.get_by_role("button", name="Apply preference").click()
        expect(status).to_have_text("Preferred uplink: Wi-Fi")
        capture(page, "1.3  Wi-Fi shown as preferred after applying")
        observed = forwarder.send_request()

        # Assert. A successful response alone cannot identify its path.
        attach_observation("Expected Wi-Fi source and actual receiver receipt", {
            "expected_source": "127.0.0.3", "previous_source": initial["receiver"]["source"], **observed})
        assert observed["status"] == 200
        assert observed["receiver"]["id"] == observed["request_id"]
        assert observed["receiver"]["connection"] != initial["receiver"]["connection"]
        assert observed["receiver"]["source"] == "127.0.0.3", (
            f"Wi-Fi is preferred (127.0.0.3), but the receiver observed {observed['receiver']['source']}"
        )
