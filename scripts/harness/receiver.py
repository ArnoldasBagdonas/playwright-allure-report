"""Small HTTPS receiver for measuring a connection before common upstream NAT."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
import ssl
import threading
import time

from .endpoints import HttpsEndpoints, endpoint_tls, receiver_server


class ReceiverObserver:
    """Index the receiver's own observations by the client's outgoing request ID."""

    def __init__(self):
        self.receipts = {}
        self.lock = threading.Lock()

    def record_response(self, sample):
        if sample.get("receipt") is not None:
            with self.lock:
                self.receipts[sample["request_id"]] = sample["receipt"]

    def read_receipt(self, request_id):
        with self.lock:
            return self.receipts.get(request_id)

    @staticmethod
    def wait_for_source(samples, source, since, timeout):
        # Return the measurements at the end of the observation window, even on mismatch.
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            window = [s for s in samples if s["observed_at"] >= since]
            if any(s.get("receipt", {}).get("source") == source for s in window):
                return window
            time.sleep(0.25)
        return [s for s in samples if s["observed_at"] >= since]


class Receiver:
    def __init__(self):
        self.observer = ReceiverObserver()

    def start_dns_listeners(self, config, directory, resources, *, labels=("A", "B")):
        return HttpsEndpoints(config, directory, resources, on_receipt=self.observer.record_response, labels=labels)


    def start_local_readings(self, config, directory, resources):
        address = config["addresses"]["A"]
        name = config["dns_name"]
        tls, cert = endpoint_tls(directory, name)
        server = receiver_server((address, 0), ReadingHandler, config.get("receiver_interface"))
        resources.callback(server.server_close)
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        resources.callback(worker.join)
        resources.callback(server.shutdown)
        return {"address": address, "port": server.server_port, "tls_name": name, "ca_file": str(cert)}


class ReadingHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.connection_id = secrets.token_hex(16)

    def do_GET(self):
        match = re.fullmatch(r"/reading/([a-f0-9]{32})", self.path)
        if not match:
            self.send_error(404)
            return
        data = json.dumps({"id": match[1], "source": self.client_address[0],
                           "connection": self.connection_id}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", required=True)
    parser.add_argument("--port", type=int, default=17444)
    parser.add_argument("--cert", required=True)
    parser.add_argument("--key", required=True)
    args = parser.parse_args()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(args.cert, args.key)
    with ThreadingHTTPServer((args.bind, args.port), ReadingHandler) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
