"""Ordinary Playwright actions. The test owns the expected values."""
import hashlib
import re
from urllib.parse import urlsplit

import allure
from playwright.sync_api import Error as BrowserError

from .bench import attach_observation
from .visual import compare_images, write_comparison_image


class RouterWebUi:
    def __init__(self, launch, transport, origin, trace_dir=None):
        self.launch = launch
        self.browser = None
        self.transport = transport
        self.origin = origin
        self.trace_dir = trace_dir
        self.trace_path = None
        self.session_number = 0
        self.context = None
        self.editor = None
        self.dns = DnsPage(self, "dns")
        self.routing = RoutingPage(self, "routing")
        self.ethernet = EthernetPage(self, "ethernet")
        self.firewall = FirewallPage(self, "firewall")
        self.wifi = WifiPage(self, "wifi")
        self.administration = AdministrationPage(self, "system")
        self.diagnostics = DiagnosticsPage(self, "diagnostics")
        self.overview = RouterPage(self, "overview")
        self.dhcp = RouterPage(self, "dhcp")

    def close(self):
        if self.context is not None:
            try:
                if self.trace_path is not None:
                    self.context.tracing.stop(path=self.trace_path)
            finally:
                self.trace_path = None
                self.context.close()
                self.context = None
                self.editor = None

    def shutdown(self):
        self.close()
        if self.browser is not None:
            self.browser.close()
            self.browser = None

    def sign_in(self):
        self.open_sign_in_page()
        self.submit_sign_in()

    def open_sign_in_page(self):
        self.close()
        if self.browser is None:
            self.browser = self.launch()
        self.context = self.browser.new_context(service_workers="block", viewport={"width": 1440, "height": 900},
                                                device_scale_factor=1, locale="en-US", timezone_id="UTC",
                                                reduced_motion="reduce", color_scheme="light")
        self.page = self.context.new_page()
        self.page.set_default_timeout(20000)
        self.page.goto(self.origin + "/", wait_until="domcontentloaded", timeout=35000)
        if urlsplit(self.page.url).netloc != urlsplit(self.origin).netloc:
            raise RuntimeError("Login redirected away from the configured management origin")
        self.page.get_by_role("button", name="Sign in", exact=True).wait_for(state="visible")

    def submit_sign_in(self):
        if urlsplit(self.page.url).netloc != urlsplit(self.origin).netloc:
            raise RuntimeError("The sign-in page left the configured management origin")
        self.page.locator('input[name="username"]').fill(self.transport.username)
        self.page.locator('input[name="password"]').fill(self.transport.password)
        self.page.get_by_role("button", name="Sign in", exact=True).click()
        self.page.get_by_role("heading", name="Overview", exact=True).wait_for(timeout=35000)
        self.login_heading = self.page.get_by_role("heading", name="Overview", exact=True).inner_text()
        self.page.locator("#connection-label").filter(has_text="Connected").wait_for(timeout=35000)
        self.connection_label = self.page.locator("#connection-label").inner_text()
        self.page.locator('[data-view="dns"]').click()
        self.editor = self.page.locator("#edit-DNS_RECORDS")
        self.editor.wait_for()
        if self.trace_dir is not None:
            # Start after authentication. Traces contain private DOM and network data.
            self.trace_dir.mkdir(exist_ok=True, mode=0o700)
            self.session_number += 1
            self.context.tracing.start(screenshots=True, snapshots=True, sources=False)
            self.trace_path = self.trace_dir / f"session-{self.session_number:03d}.zip"

    def click_settings_action(self, action):
        controls = {"save": ("#commit-change", "commit"), "discard": ("#discard-change", "discard"),
                    "confirm": ("#confirm-change", "confirm"), "revert": ("#revert-change", "revert")}
        selector, endpoint = controls[action]
        with self.page.expect_request(
            lambda req: req.method == "POST" and req.url == self.origin + "/api/" + endpoint,
            timeout=50000,
        ) as submitted:
            self.page.locator(selector).click()
        request = submitted.value
        response = request.response()
        observed = {"posted": request.post_data, "http_status": None, "body": {}, "network_error": request.failure}
        if response is not None:
            observed["http_status"] = response.status
            try:
                observed["body"] = response.json()
            except ValueError:
                pass
        return observed

    def open_page(self, name):
        self.page.locator(f'[data-view="{name}"]').click()
        self.wait_for_refresh()

    def wait_for_refresh(self):
        # Wait for an actual refresh initiated on this view, including its DOM render.
        refresh = self.page.locator("#refresh-button")
        with self.page.expect_response(lambda r: "/api/snapshot/" in r.url):
            refresh.click()
        self.page.locator('#refresh-button[aria-busy="true"]').wait_for(state="hidden")

    def click_save_and_reboot(self):
        return self.click_settings_action("save")

    def click_keep_these_settings(self):
        return self.click_settings_action("confirm")

    def click_revert(self):
        return self.click_settings_action("revert")

    def click_discard_changes(self):
        return self.click_settings_action("discard")

    def is_trial_visible(self):
        return self.page.locator("#confirm-change").is_visible()

    def is_draft_visible(self):
        return self.page.locator("#pending-changes").is_visible()


class RouterPage:
    def __init__(self, ui, name):
        self.ui = ui
        self.name = name

    def open(self):
        self.ui.open_page(self.name)

    def _field(self, name):
        return self.ui.page.locator(f'[name="{name}"]:visible')


class DnsPage(RouterPage):
    def _find_editor_row(self, name):
        for row in self.ui.editor.locator(".entry-row").all():
            if row.locator("input").nth(0).input_value() == name:
                return row
        return None

    def read_edited_address(self, name):
        row = self._find_editor_row(name)
        return None if row is None else row.locator("input").nth(1).input_value()

    def _published_row(self, name):
        hostname_cell = self.ui.page.get_by_role("cell", name=name, exact=True)
        return self.ui.page.locator("#dns-table tr").filter(has=hostname_cell)

    def edit_record(self, name, address):
        row = self._find_editor_row(name)
        if address is None:
            if row is not None:
                row.get_by_role("button", name="Remove").click()
        else:
            if row is None:
                self.ui.editor.get_by_role("button", name="Add entry").click()
                row = self.ui.editor.locator(".entry-row").last
                row.locator("input").nth(0).fill(name)
            row.locator("input").nth(1).fill(address)

    def read_published_address(self, hostname):
        row = self._published_row(hostname)
        return row.get_by_role("cell").nth(1).inner_text() if row.count() else None

    def get_published_address_cell(self, hostname):
        return self._published_row(hostname).get_by_role("cell").nth(1)

    def click_add_entry(self):
        self.ui.editor.get_by_role("button", name="Add entry").click()

    def set_new_hostname(self, hostname):
        self.ui.editor.locator(".entry-row").last.locator("input").nth(0).fill(hostname)

    def set_record_address(self, hostname, address):
        self.get_edited_address_field(hostname).fill(address)

    def get_edited_address_field(self, hostname):
        return self._find_editor_row(hostname).locator("input").nth(1)


class RoutingPage(RouterPage):
    def read_ethernet_metric(self):
        return self._field("ETH_METRIC").input_value()

    def read_wifi_metric(self):
        return self._field("WIFI_METRIC").input_value()

    def set_ethernet_metric(self, metric):
        self._field("ETH_METRIC").fill(str(metric))

    def set_wifi_metric(self, metric):
        self._field("WIFI_METRIC").fill(str(metric))

    def enable_routing(self):
        self._field("ROUTER").check()


class EthernetPage(RouterPage):
    def enable_lan(self):
        self.ui.page.get_by_role("checkbox", name="Enable Ethernet Port 1, LAN", exact=True).check()

    def set_lan_address(self, address, netmask):
        self._field("ETH_LAN_ADDRESS").fill(address)
        self._field("ETH_LAN_NETMASK").fill(netmask)

    def enable_dhcp(self, first_address, last_address):
        self._field("ETH_DHCP_SERVER").check()
        self._field("ETH_DHCP_START").fill(first_address)
        self._field("ETH_DHCP_END").fill(last_address)


class FirewallPage(RouterPage):
    def enable_lan_to_wan(self):
        self._field("LAN_WAN").check()

    def enable_wifi_nat(self):
        self._field("NAT_WIFI").check()


class WifiPage(RouterPage):
    def read_ap_address(self):
        return self._field("AP_ADDRESS").input_value()


class DiagnosticsPage(RouterPage):
    def _read_system_info(self, name):
        label = self.ui.page.locator("#system-info").get_by_text(name, exact=True)
        return label.locator("..").locator("dd").inner_text()

    def read_device_id(self):
        return self._read_system_info("Factory device ID")

    def read_linux_kernel(self):
        return self._read_system_info("Linux kernel")


class AdministrationPage(RouterPage):
    def select_firmware_package(self, package):
        self.ui.page.locator("#firmware-file").set_input_files(str(package))

    def start_firmware_upload(self):
        page, origin = self.ui.page, self.ui.origin
        with page.expect_response(lambda response: response.url == origin + "/api/firmware/begin"
                                  and response.request.method == "POST", timeout=60000) as begun:
            page.locator("#firmware-submit").click()
        response = begun.value
        if not response.ok or response.json().get("ok") is not True:
            raise RuntimeError("The router rejected the firmware upload")

    def decide_firmware_trial(self, decision):
        label, endpoint = {"confirm": ("Confirm firmware", "confirm"), "revert": ("Roll back", "revert")}[decision]
        page, origin = self.ui.page, self.ui.origin
        with page.expect_request(lambda request: request.method == "POST"
                                 and request.url == origin + "/api/firmware/" + endpoint, timeout=50000):
            page.locator("#notice").get_by_role("button", name=label, exact=True).click()

    def click_restore_factory_settings(self):
        page = self.ui.page
        with page.expect_response(lambda r: r.url.endswith("/api/config/factory-reset")) as action:
            page.get_by_role("button", name="Restore factory settings", exact=True).click()
        self.ui.wait_for_refresh()
        return action.value.status


class BrowserObserver:
    def __init__(self, ui, evidence, reference_dir=None):
        self.ui = ui
        self.evidence = evidence
        self.reference_dir = reference_dir
        self.comparisons = {}
        self.capture_ids = set()

    def capture_full_page(self, identifier, caption, *, transient=False):
        if not re.fullmatch(r"(?:[1-9]\d*|setup)\.[1-9]\d*", identifier) or identifier in self.capture_ids:
            raise ValueError(f"Invalid or duplicate capture ID {identifier}")
        self.capture_ids.add(identifier)
        name = f"{identifier}  {caption}"
        if transient and not self.ui.page.locator("#notice-title:visible").filter(
                has_text=re.compile(r"restart|reconnect|applying|saving", re.I)).count():
            self.evidence.log("observation_unavailable", label=name, reason="Transient notice not visible")
            attach_observation(name, {"screenshot": "Restart notice already gone"})
            return
        try:
            page = self.ui.page
            if not transient:
                page.evaluate("document.fonts.ready.then(() => true)")
            png = page.screenshot(full_page=True, animations="disabled", caret="hide",
                                  mask=[page.locator('input[type=password]:visible')])
        except BrowserError:
            if not transient:
                raise
            self.evidence.log("observation_unavailable", label=name, reason="Page unavailable during restart")
            attach_observation(name, {"screenshot": "Page unavailable during restart"})
            return
        run = self.evidence.path.parent
        folder = run / "screenshots" / f"{self.evidence.case}-{self.evidence.scope}"
        folder.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", caption.lower()).strip("-")[:100]
        path = folder / f"{identifier}-{slug}.png"
        path.write_bytes(png)
        self.evidence.log("screenshot", label=name, component="Full page", path=path.relative_to(run).as_posix(),
                          sha256=hashlib.sha256(png).hexdigest())
        allure.attach(png, name=name, attachment_type=allure.attachment_type.PNG)
        if transient or identifier.startswith(("99.", "setup.")):
            return
        candidates = run / "visual-candidates"
        candidates.mkdir(exist_ok=True)
        candidate = candidates / f"{self.evidence.case}-{self.evidence.scope}-{identifier}.png"
        # Normalize volatile text only in the comparison copy. Keep the original as evidence.
        rectangles = page.locator("#last-sync, #refresh-glyph, #notice-detail").evaluate_all("""elements =>
            elements.filter(e => e.getClientRects().length).map(e => {
                const r = e.getBoundingClientRect();
                return [Math.floor(r.left+scrollX), Math.floor(r.top+scrollY),
                        Math.ceil(r.right+scrollX), Math.ceil(r.bottom+scrollY)];
            }).filter(r => r[2] > r[0] && r[3] > r[1])""")
        write_comparison_image(path, candidate, rectangles)
        if self.reference_dir is not None:
            reference = self.reference_dir / candidate.name
            difference = folder / (path.stem + "-diff.png")
            observation = compare_images(candidate, reference, difference)
            self.comparisons[name] = observation
            if reference.is_file():
                allure.attach.file(str(reference), name=name + " · reviewed reference",
                                   attachment_type=allure.attachment_type.PNG)
            if observation.difference:
                allure.attach.file(str(difference), name=name + " · pixel difference",
                                   attachment_type=allure.attachment_type.PNG)
