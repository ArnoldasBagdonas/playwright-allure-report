"""EDGE Router management, settings lifecycle and independent status observation."""
import base64
import hashlib
import http.client
import ipaddress
import json
import socket
import ssl
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from .baseline import digest
from .serial_control import reboot as reboot_over_usb

TRIAL = "awaiting_confirmation"


def resolve_management_ip(config):
    if config.get("management_ip"):
        return str(ipaddress.IPv4Address(config["management_ip"]))
    hostname = (config.get("mdns_hostname") or "").rstrip(".")
    if not hostname.lower().endswith(".local") or not hostname[:-6]:
        raise ValueError("Set management_ip or supply the router's .local name in mdns_hostname")

    # Synchronous Playwright can already own the current thread's asyncio loop.
    with ThreadPoolExecutor(max_workers=1) as worker:
        return worker.submit(resolve_mdns_ipv4, hostname).result()


def resolve_mdns_ipv4(hostname):
    from zeroconf import AddressResolverIPv4, IPVersion, Zeroconf

    with closing(Zeroconf(ip_version=IPVersion.V4Only)) as multicast:
        query = AddressResolverIPv4(hostname + ".")
        query.request(multicast, 4000)
        addresses = sorted(set(query.parsed_addresses()))
    if len(addresses) != 1:
        raise RuntimeError(f"mDNS lookup for {hostname} returned {addresses}. "
                           "Use the router's advertised link or set management_ip explicitly.")
    return addresses[0]


class ManagementApi:
    def __init__(self, config):
        self.ip = resolve_management_ip(config)
        self.name = config["certificate_name"]
        self.context = ssl.create_default_context(cafile=config.get("management_ca"))
        credentials = dict(line.split(": ", 1) for line in
                           Path(config.get("credentials_file", "/run/edge-qa-login")).read_text().splitlines() if ": " in line)
        self.username = credentials["Username"]
        self.password = credentials["Password"]
        self.auth = base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
        self.ip_entry = config.get("ip_entry", False)

    def connect(self):
        raw = socket.create_connection((self.ip, 443), timeout=5)
        try:
            return self.context.wrap_socket(raw, server_hostname=self.name)
        except BaseException:
            raw.close()
            raise

    def read_response(self, path):
        with self.connect() as stream:
            request = (f"GET {path} HTTP/1.1\r\nHost: {self.name}\r\n"
                       f"Authorization: Basic {self.auth}\r\nConnection: close\r\n\r\n")
            stream.sendall(request.encode())
            response = http.client.HTTPResponse(stream)
            response.begin()
            data = response.read()
            try:
                payload = json.loads(data)
            except ValueError:
                payload = {}
            return {"http_status": response.status, "body": payload}

    def get(self, path):
        return self.read_response(path)["body"]

    def public_settings(self):
        return self.get("/api/config")["settings"]

    def status(self):
        return self.get("/api/status")

    def browser_route(self):
        # Chrome verifies hostnames normally. Some appliances redirect the initial
        # navigation to an IP absent from the SAN. Pin only the verified leaf key.
        args = [f"--host-resolver-rules=MAP {self.name} {self.ip}", "--no-proxy-server"]
        if not self.ip_entry:
            return f"https://{self.name}", args
        with self.connect() as stream:
            certificate = stream.getpeercert(binary_form=True)
        pubkey = subprocess.check_output(["openssl", "x509", "-inform", "DER", "-pubkey", "-noout"],
                                         input=certificate)
        spki = subprocess.check_output(["openssl", "pkey", "-pubin", "-outform", "DER"], input=pubkey)
        pin = base64.b64encode(hashlib.sha256(spki).digest()).decode()
        args.append(f"--ignore-certificate-errors-spki-list={pin}")
        return f"https://{self.ip}", args


class StatusObserver:
    def __init__(self, transport, evidence):
        self.management = transport
        self.evidence = evidence
        self.condition = threading.Condition()
        self.samples = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.watch, daemon=True)

    def watch(self):
        while not self.stop.is_set():
            start = time.monotonic()
            try:
                status = self.management.status()
                row = {k: status[k] for k in ("uptime_seconds", "state", "transaction_id", "confirm_remaining")}
                # The status was sampled between send and receive. Uptime is rounded down to whole seconds.
                row["boot_low"] = start - row["uptime_seconds"] - 1
                row["boot_high"] = time.monotonic() - row["uptime_seconds"]
                row["boot"] = (row["boot_low"] + row["boot_high"]) / 2
            except (OSError, KeyError, ValueError, RuntimeError, http.client.HTTPException) as error:
                row = {"error": type(error).__name__}
            row["when"] = time.monotonic()
            with self.condition:
                self.samples.append(row)
                self.evidence.log("status", **row)
                self.condition.notify_all()
            self.stop.wait(2)

    def close(self):
        self.stop.set()
        self.thread.join()

    def read_status(self):
        return self.wait(since=time.monotonic())

    def read_dns_address(self, hostname):
        records = self.management.get("/api/dns").get("records", [])
        return next((row["address"] for row in records if row["name"] == hostname
                     and row["source"] == "manual"), None)

    def read_interfaces(self):
        return self.management.status()

    def read_settings(self):
        return self.management.public_settings()

    def wait_for_reboot(self, previous, since, timeout=150):
        sample = self.wait(since=since, after_boot=previous["boot"], timeout=timeout)
        self.evidence.log("observed_boot", sample=sample)
        return sample

    def wait(self, state=None, *, since, after_boot=None, timeout=150):
        end = time.monotonic() + timeout
        with self.condition:
            while True:
                for row in self.samples:
                    if row["when"] <= since or "state" not in row or (state is not None and row["state"] != state):
                        continue
                    if after_boot is None or row["boot"] > after_boot + 5:
                        return row
                remaining = end - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"Timed out waiting for {state} on the expected boot")
                self.condition.wait(remaining)


class Router:
    def __init__(self, config, management, web_ui, observer, evidence, marker, reference):
        self.config, self.management, self.web_ui = config, management, web_ui
        self.endpoints = None
        self.observer, self.evidence, self.marker = observer, evidence, marker
        self.reference = reference
        self.dns_name, self.endpoint_addresses = config["dns_name"], config["addresses"]
        interfaces = management.status()
        self.wan_addresses = {interfaces[link]["address"] for link in ("ethernet", "client")
                              if interfaces[link]["role"] == "wan" and interfaces[link]["address"]}
        self.original = None

    def runtime_dns_address(self):
        return self.observer.read_dns_address(self.dns_name)

    def current_status(self, state=None):
        return self.observer.wait(state, since=time.monotonic())

    def reconnect_to_trial(self, since, previous_boot):
        self.web_ui.close()
        trial = self.observer.wait(since=since, after_boot=previous_boot)
        self.evidence.log("trial", transaction=trial["transaction_id"], remaining=trial["confirm_remaining"])
        self.web_ui.sign_in()
        return trial

    def prepare_record(self, address):
        """Fixture-only operation. A rejected setup cannot provide a usable test state."""
        self.web_ui.sign_in()
        if self.web_ui.dns.read_edited_address(self.dns_name) != address:
            previous = self.current_status()
            started = time.monotonic()
            self.web_ui.dns.edit_record(self.dns_name, address)
            response = self.web_ui.click_save_and_reboot()
            if response["body"].get("ok") is not True:
                raise RuntimeError("Could not stage the fixture DNS record")
            trial = self.reconnect_to_trial(started, previous["boot"])
            if trial["state"] != TRIAL or self.web_ui.dns.read_edited_address(self.dns_name) != address:
                raise RuntimeError("Fixture DNS record did not enter the requested trial")
            started = time.monotonic()
            response = self.web_ui.click_keep_these_settings()
            if response["body"].get("storage") != "eeprom":
                raise RuntimeError("Could not persist the fixture DNS record")
            self.observer.wait("idle", since=started)
            self.web_ui.sign_in()

    def neutral_settings_digest(self):
        # Exclude only the reserved test record. All other public fields must match the reference.
        settings = self.management.public_settings()
        if "DNS_RECORDS" in settings:
            settings["DNS_RECORDS"] = ";".join(record for record in settings["DNS_RECORDS"].split(";")
                                                if record.split(",")[0] != self.dns_name)
        return digest(settings)

    def reserve(self):
        settings = self.management.public_settings()
        if self.marker.exists():
            old = json.loads(self.marker.read_text())
            if old["ip"] != self.management.ip or old["name"] != self.dns_name:
                raise RuntimeError("Recovery marker belongs to another bench")
            self.original = old
            self.restore()
            settings = self.management.public_settings()
        if self.current_status()["state"] != "idle":
            raise RuntimeError("Cannot reserve a bench with an existing staged or active transaction")
        self.web_ui.sign_in()
        if self.web_ui.dns.read_edited_address(self.dns_name) is not None or self.runtime_dns_address() is not None:
            raise ValueError("Choose an unused bench DNS name")
        if digest(settings) != self.reference["settings_sha256"]:
            raise RuntimeError("Bench settings differ from the commissioned baseline before setup")
        clean = {k: v for k, v in settings.items() if k != "DNS_RECORDS"}
        old = dict(ip=self.management.ip, name=self.dns_name, before=digest(settings),
                   other=digest(clean), dns_hash=digest(settings.get("DNS_RECORDS", "")))
        new = self.marker.with_suffix(".tmp")
        new.write_text(json.dumps(old))
        new.replace(self.marker)
        self.original = old

    def restore(self):
        if self.original is None:
            return
        # A previous run may have stopped between staging and reboot. Only touch
        # a candidate whose complete unrelated configuration matches our snapshot.
        end = time.monotonic() + 150
        while True:
            try:
                st = self.management.status()
                if st["state"] in {"idle", "staged", TRIAL}:
                    break
            except (OSError, http.client.HTTPException):
                pass
            if time.monotonic() >= end:
                raise RuntimeError("Device unavailable for restoring the bench DNS record")
            time.sleep(2)
        config = self.management.public_settings()
        unrelated = {k: v for k, v in config.items() if k != "DNS_RECORDS"}
        records = config.get("DNS_RECORDS", "").split(";")
        rest = ";".join(r for r in records if r.split(",")[0] != self.dns_name)
        owned = [r.partition(",")[2] for r in records if r.partition(",")[0] == self.dns_name]
        if (digest(unrelated) != self.original["other"] or digest(rest) != self.original["dns_hash"]
                or any(ip not in self.endpoint_addresses.values() for ip in owned)):
            raise RuntimeError("Other settings changed; inspect the recovery marker")
        if st["state"] == "staged":
            self.web_ui.sign_in()
            self.web_ui.click_discard_changes()
        if st["state"] == TRIAL:
            self.web_ui.sign_in()
            trial = self.current_status(TRIAL)
            when = time.monotonic()
            self.web_ui.click_revert()
            self.web_ui.close()
            # Cleanup can also finish via natural expiry if the trial is nearly over.
            self.observer.wait("idle", since=when, after_boot=trial["boot"])
        self.prepare_record(None)
        if digest(self.management.public_settings()) != self.original["before"]:
            raise RuntimeError("Cleanup could not restore the reserved configuration")
        self.marker.unlink()
        self.original = None
        self.evidence.log("restored", all_public_settings_match=True)

    def prepare_dns_record(self, address):
        self.reserve()
        self.prepare_record(address)

    def reboot(self):
        reboot_over_usb(self.config)

    def switch_management(self, config):
        self.observer.close()
        self.web_ui.shutdown()
        self.management, self.web_ui, self.observer = self.open_management(config, self.web_ui)
