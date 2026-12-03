import argparse
import hmac
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ALLOWED_ORIGINS = {
    "http://localhost:1420",
    "http://127.0.0.1:1420",
    "http://tauri.localhost",
    "https://tauri.localhost",
    "tauri://localhost",
}


class SpikeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        return

    def _allowed_origin(self):
        origin = self.headers.get("Origin")
        if origin is None:
            return None, True
        return origin, origin in ALLOWED_ORIGINS

    def _send_json(self, status, payload, origin=None):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.end_headers()
        self.wfile.write(body)

    def _check_request(self):
        port = self.server.server_address[1]
        host = self.headers.get("Host", "")
        if host not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            self._send_json(403, {"error": "bad host"})
            return False

        origin, origin_ok = self._allowed_origin()
        if not origin_ok:
            self._send_json(403, {"error": "bad origin"})
            return False

        token = getattr(self.server, "token")
        provided = self.headers.get("X-TDPRT-Token", "")
        if not hmac.compare_digest(provided, token):
            self._send_json(401, {"error": "missing or invalid token"}, origin)
            return False

        return True

    def do_OPTIONS(self):
        origin, origin_ok = self._allowed_origin()
        if not origin_ok:
            self._send_json(403, {"error": "bad origin"})
            return
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", origin or "")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "X-TDPRT-Token, Content-Type")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Vary", "Origin")
        self.end_headers()

    def do_GET(self):
        if not self._check_request():
            return
        origin, _ = self._allowed_origin()
        if self.path == "/health":
            self._send_json(200, {"ok": True, "service": "tdprt-backend-spike"}, origin)
            return
        self._send_json(404, {"error": "not found"}, origin)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--token", required=True)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), SpikeHandler)
    server.daemon_threads = True
    server.token = args.token
    print(f"PORT={server.server_address[1]}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
