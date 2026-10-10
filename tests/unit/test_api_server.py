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
    assert json.loads(exc.value.read()) == {"error": "method not allowed: POST"}


def test_options_is_405_over_http(base_url):
    req = urllib.request.Request(base_url + "/health", method="OPTIONS")
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req)
    assert exc.value.code == 405
    assert json.loads(exc.value.read()) == {"error": "method not allowed: OPTIONS"}


def test_head_is_405_without_body(base_url):
    req = urllib.request.Request(base_url + "/health", method="HEAD")
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req)
    assert exc.value.code == 405
    assert exc.value.read() == b""


def test_foreign_host_header_is_403(base_url):
    port = base_url.rsplit(":", 1)[1]
    req = urllib.request.Request(base_url + "/health", headers={"Host": f"evil.example:{port}"})
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req)
    assert exc.value.code == 403
    assert json.loads(exc.value.read()) == {"error": f"forbidden host: evil.example:{port}"}


def test_missing_host_header_is_403(base_url):
    import socket
    port = int(base_url.rsplit(":", 1)[1])
    with socket.create_connection(("127.0.0.1", port)) as s:
        s.sendall(b"GET /health HTTP/1.0\r\n\r\n")
        data = s.recv(4096)
    assert data.startswith(b"HTTP/1.0 403") or data.startswith(b"HTTP/1.1 403")


def test_localhost_host_header_ok(base_url):
    port = base_url.rsplit(":", 1)[1]
    for host in (f"localhost:{port}", f"127.0.0.1:{port}", "localhost", "127.0.0.1"):
        req = urllib.request.Request(base_url + "/health", headers={"Host": host})
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
