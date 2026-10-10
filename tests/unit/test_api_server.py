"""HTTP round-trip tests for api/server.py on an ephemeral port."""
import json
import threading
import urllib.error
import urllib.request

import pytest

from api import server


@pytest.fixture
def base_url():
    httpd = server.make_server(0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_binds_loopback_only():
    httpd = server.make_server(0)
    try:
        assert httpd.server_address[0] == "127.0.0.1"
    finally:
        httpd.server_close()


def test_health_over_http(base_url):
    with urllib.request.urlopen(base_url + "/health") as resp:
        assert resp.status == 200
        assert resp.headers["Content-Type"] == "application/json"
        assert json.loads(resp.read()) == {"ok": True}


def test_error_status_and_body_over_http(base_url):
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(base_url + "/nope")
    assert exc.value.code == 404
    assert json.loads(exc.value.read()) == {"error": "not found: /nope"}


def test_post_is_405_over_http(base_url):
    req = urllib.request.Request(base_url + "/health", data=b"", method="POST")
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req)
    assert exc.value.code == 405
