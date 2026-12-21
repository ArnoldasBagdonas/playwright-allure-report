"""Sample a physical client through an independently reachable control channel."""
from contextlib import contextmanager
import http.client
import json
from pathlib import Path
import re
import select
import shlex
import subprocess
import sys
import threading
import time

from .bench import attach_observation, run_equipment


class TrafficClient:
    def __init__(self, spec, record_response=None):
        self.record_response = record_response
        self.spec = spec
        source = Path(__file__).with_name("peer_traffic.py").read_text()
        if spec.get("ssh"):
            command = ["ssh", "-oBatchMode=yes", "-oConnectTimeout=5", "-oStrictHostKeyChecking=yes",
                       "--", spec["ssh"], "python3 -u -c " + shlex.quote(source)]
        else:
            command = [*spec.get("prefix", []), sys.executable, "-u", "-c", source]
        payload = dict(spec, ca=Path(spec["ca_file"]).read_text())
        self.proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()

    def reading(self, mode="fresh"):
        self.proc.stdin.write(mode + "\n")
        self.proc.stdin.flush()
        if not select.select([self.proc.stdout], [], [], 25)[0]:
            raise TimeoutError("Physical peer control channel did not respond")
        result = json.loads(self.proc.stdout.readline())
        result["observed_at"] = time.monotonic()
        if self.record_response is not None:
            self.record_response(result)
        return result

    @contextmanager
    def sampling(self, mode):
        stop = threading.Event()
        samples = []
        errors = []

        def observe():
            try:
                while not stop.is_set():
                    samples.append(self.reading(mode))
                    stop.wait(1)
            except Exception as error:
                errors.append(error)

        worker = threading.Thread(target=observe)
        worker.start()
        try:
            yield samples
        finally:
            stop.set()
            worker.join()
            attach_observation(f"{mode.capitalize()} connection requests and receiver receipts", samples)
            if errors:
                raise errors[0]


class ClientObserver:
    def __init__(self, router):
        self.router = router

    def read_lease(self):
        return json.loads(run_equipment(self.router.rig["wired_lan"]["lease"]))


class NetworkClient:
    def __init__(self, router):
        self.router = router
        self.observer = ClientObserver(router)

    def renew_dhcp_lease(self):
        run_equipment(self.router.rig["wired_lan"]["renew"])

    def resolve_name(self, hostname, *, peer):
        command = ["dig", "+time=2", "+tries=1", "+noall", "+comments", "+answer", "@" + peer["dns"], hostname, "A"]
        if peer.get("ssh"):
            command = ["ssh", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes", "--", peer["ssh"], shlex.join(command)]
        else:
            command = [*peer.get("prefix", []), *command]
        response = run_equipment(command)
        status = re.search(r"status: ([A-Z]+)", response)
        records = [line.split() for line in response.splitlines() if line and not line.startswith(";")]
        observed = {"rcode": status[1] if status else None,
                    "answers": [row[4] for row in records if len(row) == 5 and row[3] == "A"]}
        attach_observation("Fresh client DNS query", observed)
        return observed

    def send_https_request(self, mode="fresh"):
        return self.router.traffic.reading(mode)

    def sample_https_requests(self, mode):
        return self.router.traffic.sampling(mode)

    def open_session(self):
        return TrafficClient(self.router.traffic.spec, self.router.receiver.observer.record_response)

    def send_dns_service_request(self, *, after_reboot=False):
        result = self.router.endpoints.collect_client_receipt()
        if after_reboot and self.router.config.get("receiver_interface"):
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline and (
                result.get("transport_error") in {"TimeoutError", "ConnectionRefusedError", "CalledProcessError"}
                or ("bssid" in result and result["bssid"] is None)
            ):
                # A ready management page can precede usable wireless forwarding after boot.
                attach_observation("Physical client attempt during link recovery", result)
                time.sleep(2)
                result = self.router.endpoints.collect_client_receipt()
        attach_observation("Physical client and receiver receipt", result)
        return result

    def observe_dns_traffic(self):
        address = self.router.observer.read_dns_address(self.router.dns_name)
        label = next((name for name, value in self.router.endpoint_addresses.items() if value == address), "unknown")
        self.router.evidence.log("runtime_dns", label=label)
        client = None
        if self.router.evidence.scope == "physical":
            client = self.router.endpoints.collect_client_receipt()
            self.router.evidence.log("physical_probe", **client)
            if client.get("receipt_label") is not None:
                self.router.evidence.log("client_https", **client)
        return {"dns_address": address, "client": client}

    @contextmanager
    def sample_dns_traffic(self):
        stop = threading.Event()
        observations = []

        def collect():
            while not stop.is_set():
                try:
                    observations.append(self.observe_dns_traffic())
                except (OSError, KeyError, ValueError, RuntimeError, http.client.HTTPException) as error:
                    observations.append({"error": type(error).__name__})
                stop.wait(1)

        sampler = threading.Thread(target=collect)
        sampler.start()
        try:
            yield observations
        finally:
            stop.set()
            sampler.join()
        self.router.evidence.log("sampling_complete", samples=len(observations))
