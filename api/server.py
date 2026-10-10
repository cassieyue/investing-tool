"""
Local HTTP server for the iOS app. Loopback only; all logic is in api/routes.py.

    python3 -m api.server          # serves http://127.0.0.1:8765
    INVESTING_API_PORT=9000 python3 -m api.server
"""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from api import routes

HOST = "127.0.0.1"
DEFAULT_PORT = 8765


class Handler(BaseHTTPRequestHandler):
    def _respond(self) -> None:
        url = urlsplit(self.path)
        status, body = routes.handle(self.command, url.path, url.query)
        data = json.dumps(body, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _respond


def make_server(port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((HOST, port), Handler)


def main() -> None:
    port = int(os.getenv("INVESTING_API_PORT", DEFAULT_PORT))
    httpd = make_server(port)
    print(f"investing-tool API on http://{HOST}:{port} (read-only). Ctrl-C to stop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
