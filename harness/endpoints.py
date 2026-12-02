"""Two address-bound HTTPS responders; correlate a physical request with its receipt."""
import errno
import json
import re
import secrets
import shlex
import ssl
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        match = re.fullmatch(r"/probe/([a-f0-9]{32})", self.path)
        if not match:
            self.send_error(404)
            return
        nonce = match[1]
        with self.server.lock:
            if nonce not in self.server.receipts:
                self.send_error(404)
                return
            self.server.receipts[nonce] = (self.server.label, self.client_address[0])
        data = json.dumps(dict(label=self.server.label, nonce=nonce)).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class HttpsEndpoints:
    def __init__(self, config, temp, stack, on_receipt=None):
        self.on_receipt = on_receipt
        self.self_checks = {}
        self.config = config
        self.receipts = {}
        self.lock = threading.Lock()
        name = config["dns_name"]
        if not re.fullmatch(r"[a-z0-9.-]+", name):
            raise ValueError("Invalid bench DNS name")
        cert, key = temp / "endpoint.crt", temp / "endpoint.key"
        subprocess.run(["openssl", "req", "-new", "-x509", "-newkey", "rsa:2048", "-nodes",
                        "-days", "1", "-subj", "/CN=" + name, "-addext", "subjectAltName=DNS:" + name,
                        "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
        self.ca = cert.read_text()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        if set(config["addresses"]) != {"A", "B"} or len(set(config["addresses"].values())) != 2:
            raise ValueError("Two distinct local endpoint addresses are required")
        for label, ip in config["addresses"].items():
            try:
                server = ThreadingHTTPServer((ip, config["port"]), Handler)
            except OSError as error:
                if error.errno != errno.EADDRNOTAVAIL:
                    raise
                # A missing hotspot IP prevents this listener from participating.
                # Other Ethernet-only scenarios can still observe the running DNS table.
                self.self_checks[label] = dict(bind_error=str(error), exit_code=None, response={})
                continue
            stack.callback(server.server_close)
            server.socket = ctx.wrap_socket(server.socket, server_side=True)
            server.label, server.lock, server.receipts = label, self.lock, self.receipts
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            stack.callback(thread.join)
            stack.callback(server.shutdown)
            nonce = secrets.token_hex(16)
            self.receipts[nonce] = None
            check = subprocess.run(["curl", "-sS", "--noproxy", "*", "--max-time", "5",
                                  "--cacert", str(cert), "--resolve", f"{name}:{config['port']}:{ip}",
                                  f"https://{name}:{config['port']}/probe/{nonce}"],
                                  capture_output=True)
            self.self_checks[label] = dict(request_nonce=nonce, exit_code=check.returncode,
                                           response=json.loads(check.stdout) if check.returncode == 0 else {})
            self.receipts.pop(nonce)

    def collect_client_receipt(self):
        peer = self.config["peer"]
        nonce = secrets.token_hex(16)
        data = {**peer, "nonce": nonce, "port": self.config["port"], "ca": self.ca,
                "addresses": list(self.config["addresses"].values()), "name": self.config["dns_name"]}
        script = Path(__file__).with_name("client_probe.py")
        if peer.get("ssh"):
            command = ["ssh", "-oBatchMode=yes", "-oConnectTimeout=4", "-oStrictHostKeyChecking=yes",
                       "--", peer["ssh"], "python3 -c " + shlex.quote(script.read_text())]
        else:
            command = [*peer.get("prefix", []), sys.executable, str(script)]
        with self.lock:
            self.receipts[nonce] = None
        try:
            result = subprocess.run(command, input=json.dumps(data), text=True, capture_output=True, timeout=20)
        finally:
            with self.lock:
                receipt = self.receipts.pop(nonce, None)
        if receipt is not None and self.on_receipt is not None:
            self.on_receipt({"request_id": nonce, "receipt": {"id": nonce, "label": receipt[0], "source": receipt[1]}})
        if result.returncode:
            return dict(request_nonce=nonce, transport_error=f"Client exited with {result.returncode}")
        observed = json.loads(result.stdout)
        observed.update(request_nonce=nonce, receipt_label=receipt[0] if receipt else None,
                        egress=receipt[1] if receipt else None)
        return observed
