import argparse
import hmac
import json
import os
import queue
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ALLOWED_ORIGINS = {
    "http://localhost:1420",
    "http://127.0.0.1:1420",
    "http://tauri.localhost",
    "https://tauri.localhost",
    "tauri://localhost",
}


def load_env(explicit=None):
    paths = []
    if explicit:
        paths.append(Path(explicit))
    paths.extend([Path.cwd() / ".env", Path(__file__).resolve().parent.parent / ".env"])
    for path in paths:
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, value = line.split("=", 1)
            os.environ.setdefault(name.strip(), value.strip())


def alpaca_config():
    key = os.environ.get("ALPACA_API_KEY", "")
    secret = os.environ.get("ALPACA_API_SECRET", "")
    return {
        "has_key": bool(key),
        "has_secret": bool(secret),
        "paper": os.environ.get("ALPACA_PAPER", "true").lower() != "false",
        "symbol": os.environ.get("ALPACA_SYMBOL", "SPY"),
    }


def now_ms():
    return int(time.time() * 1000)


def check_alpaca_keys(key, secret, paper):
    import urllib.error
    import urllib.request

    base = "https://paper-api.alpaca.markets" if paper else "https://api.alpaca.markets"
    request = urllib.request.Request(
        f"{base}/v2/clock",
        headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status == 200, ""
    except urllib.error.HTTPError as exc:
        return False, f"auth failed ({exc.code})"
    except Exception as exc:
        return False, f"key check failed: {type(exc).__name__}"


class Feed:
    def __init__(self, feed="iex"):
        self.feed = feed if feed in {"iex", "all"} else "iex"
        self.listeners = []
        self.lock = threading.Lock()
        self.status = {"source": "starting", "detail": "starting"}
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def publish(self, event):
        with self.lock:
            listeners = list(self.listeners)
        for listener in listeners:
            listener.put(event)

    def subscribe(self):
        q = queue.Queue(maxsize=200)
        with self.lock:
            self.listeners.append(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            if q in self.listeners:
                self.listeners.remove(q)

    def set_status(self, source, detail):
        self.status = {"source": source, "detail": detail}
        self.publish({"type": "status", **self.status, "sent_ms": now_ms()})

    def run(self):
        config = alpaca_config()
        if config["has_key"] and config["has_secret"]:
            try:
                self.run_alpaca(config["symbol"])
                return
            except Exception as exc:
                self.set_status("simulated", f"alpaca unavailable: {type(exc).__name__}")
        else:
            reason = "missing ALPACA_API_SECRET" if config["has_key"] else "missing Alpaca credentials"
            self.set_status("simulated", reason)
        self.run_simulated(config["symbol"])

    def run_simulated(self, symbol):
        price = 100.0
        seq = 0
        while True:
            seq += 1
            price = round(max(1.0, price + ((seq % 5) - 2) * 0.07), 2)
            sent = now_ms()
            self.publish(
                {
                    "type": "trade",
                    "symbol": symbol or "SIM",
                    "price": price,
                    "size": 1,
                    "trade_time_ms": sent,
                    "sent_ms": sent,
                    "seq": seq,
                    "source": "simulated",
                }
            )
            time.sleep(1)

    def run_alpaca(self, symbol):
        from alpaca.data.enums import DataFeed
        from alpaca.data.live import StockDataStream

        key = os.environ["ALPACA_API_KEY"]
        secret = os.environ["ALPACA_API_SECRET"]
        ok, reason = check_alpaca_keys(key, secret, alpaca_config()["paper"])
        if not ok:
            self.set_status("alpaca", reason)
            return
        feed = DataFeed.SIP if self.feed == "all" else DataFeed.IEX
        stream = StockDataStream(
            key,
            secret,
            feed=feed,
            url_override=os.environ.get("ALPACA_STREAM_URL") or None,
        )

        async def on_trade(trade):
            trade_time = trade.timestamp
            trade_time_ms = int(trade_time.timestamp() * 1000)
            self.publish(
                {
                    "type": "trade",
                    "symbol": getattr(trade, "symbol", symbol),
                    "price": float(trade.price),
                    "size": float(getattr(trade, "size", 0)),
                    "trade_time_ms": trade_time_ms,
                    "sent_ms": now_ms(),
                    "source": "alpaca",
                }
            )

        self.set_status("alpaca", f"connecting {symbol}")
        stream.subscribe_trades(on_trade, symbol)
        self.set_status("alpaca", f"subscribed {symbol}")
        stream.run()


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

    def _send_sse(self):
        origin, _ = self._allowed_origin()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        if origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.end_headers()
        feed = getattr(self.server, "feed")
        q = feed.subscribe()
        try:
            initial = {"type": "status", **feed.status, "sent_ms": now_ms()}
            self.wfile.write(f"data: {json.dumps(initial)}\n\n".encode())
            self.wfile.flush()
            while True:
                try:
                    event = q.get(timeout=15)
                except queue.Empty:
                    event = {"type": "ping", "sent_ms": now_ms()}
                self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        finally:
            feed.unsubscribe(q)

    def do_GET(self):
        if not self._check_request():
            return
        origin, _ = self._allowed_origin()
        if self.path == "/health":
            self._send_json(200, {"ok": True, "service": "tdprt-backend-spike"}, origin)
            return
        if self.path == "/spike/config":
            config = alpaca_config()
            config["key_preview"] = "set" if config["has_key"] else "missing"
            config["secret_preview"] = "set" if config["has_secret"] else "missing"
            self._send_json(200, config, origin)
            return
        if self.path == "/spike/stream":
            self._send_sse()
            return
        self._send_json(404, {"error": "not found"}, origin)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--token", required=True)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--env-file")
    args = parser.parse_args()
    load_env(args.env_file)

    server = ThreadingHTTPServer(("127.0.0.1", args.port), SpikeHandler)
    server.daemon_threads = True
    server.token = args.token
    server.feed = Feed()
    print(f"PORT={server.server_address[1]}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
