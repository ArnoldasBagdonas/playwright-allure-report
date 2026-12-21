"""An accepting socket has one identity across requests and a fresh socket has another."""
from contextlib import ExitStack
import http.client
from http.server import ThreadingHTTPServer
import json
import ssl
import threading

from scripts.harness.receiver import ReadingHandler, Receiver


def test_receiver_distinguishes_reused_and_new_connections():
    with ThreadingHTTPServer(("127.0.0.1", 0), ReadingHandler) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        connection = http.client.HTTPConnection(*server.server_address, timeout=5)
        try:
            responses = []
            for sequence in (1, 2, 3):
                if sequence == 3:
                    connection.close()
                identifier = f"{sequence:032x}"
                connection.request("GET", "/reading/" + identifier)
                response = connection.getresponse()
                receipt = json.loads(response.read())
                assert response.status == 200
                assert receipt["id"] == identifier
                assert receipt["source"] == "127.0.0.1"
                responses.append(receipt)
            assert responses[0]["connection"] == responses[1]["connection"]
            assert responses[2]["connection"] != responses[0]["connection"]
        finally:
            connection.close()
            server.shutdown()
            worker.join()


def test_missing_or_mismatched_receiver_id_remains_visible_to_the_scenario():
    receiver = Receiver()
    receiver.observer.record_response({"request_id": "first", "error": "connection closed"})
    receiver.observer.record_response({"request_id": "second", "receipt": {"id": "stale", "source": "192.0.2.1"}})

    assert receiver.observer.read_receipt("first") is None
    observed = receiver.observer.read_receipt("second")
    assert observed["id"] == "stale"
    assert observed["source"] == "192.0.2.1"


def test_local_receiver_reports_a_numbered_https_request(tmp_path):
    with ExitStack() as resources:
        endpoint = Receiver().start_local_readings(
            {"addresses": {"A": "127.0.0.1"}, "dns_name": "localhost"}, tmp_path, resources
        )
        trust = ssl.create_default_context(cafile=endpoint["ca_file"])
        connection = http.client.HTTPSConnection("localhost", endpoint["port"], context=trust, timeout=5)
        resources.callback(connection.close)
        request_id = "1" * 32

        connection.request("GET", "/reading/" + request_id)
        response = connection.getresponse()
        receipt = json.loads(response.read())

        assert response.status == 200
        assert receipt["id"] == request_id
        assert receipt["source"] == endpoint["address"]
