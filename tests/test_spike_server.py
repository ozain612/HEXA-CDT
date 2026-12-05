import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "backend" / "spike_server.py"


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def start_server(token="test-token", env_file=None):
    port = free_port()
    env = os.environ.copy()
    env["ALPACA_API_KEY"] = "test-key"
    env["ALPACA_API_SECRET"] = ""
    if env_file is None:
        env["ALPACA_SYMBOL"] = "SIM"
    command = [sys.executable, str(SERVER), "--token", token, "--port", str(port)]
    if env_file:
        command += ["--env-file", str(env_file)]
    process = subprocess.Popen(
        command,
        cwd=tempfile.gettempdir(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    wait_until_ready(process, port, token)
    return process, port


def wait_until_ready(process, port, token):
    for _ in range(50):
        if process.poll() is not None:
            error = process.stderr.read().strip()
            raise RuntimeError(f"server exited early: {error}")
        try:
            request("GET", f"http://127.0.0.1:{port}/health", token)
            return
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("server did not start")


def request(method, url, token, origin=None):
    headers = {"X-TDPRT-Token": token}
    if origin is not None:
        headers["Origin"] = origin
    req = urllib.request.Request(url, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=2) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8"))


def test_health_requires_token():
    process, port = start_server()
    try:
        status, body = request("GET", f"http://127.0.0.1:{port}/health", "wrong-token")
        assert status == 401
        assert body["error"] == "missing or invalid token"

        status, body = request("GET", f"http://127.0.0.1:{port}/health", "test-token")
        assert status == 200
        assert body == {"ok": True, "service": "tdprt-backend-spike"}
    finally:
        process.terminate()
        process.wait(timeout=5)


def test_allows_tauri_origin_and_rejects_bad_origin():
    process, port = start_server()
    try:
        status, body = request(
            "GET",
            f"http://127.0.0.1:{port}/health",
            "test-token",
            origin="tauri://localhost",
        )
        assert status == 200
        assert body["ok"] is True

        status, body = request(
            "GET",
            f"http://127.0.0.1:{port}/health",
            "test-token",
            origin="https://evil.example",
        )
        assert status == 403
        assert body["error"] == "bad origin"
    finally:
        process.terminate()
        process.wait(timeout=5)


def test_rejects_wrong_host_header():
    process, port = start_server()
    try:
        conn = socket.create_connection(("127.0.0.1", port), timeout=2)
        request = (
            f"GET /health HTTP/1.1\r\n"
            f"Host: evil.example\r\n"
            f"X-TDPRT-Token: test-token\r\n"
            f"Connection: close\r\n\r\n"
        )
        conn.sendall(request.encode("utf-8"))
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = conn.recv(4096)
            if not chunk:
                break
            response += chunk
        conn.close()
        head = response.split(b"\r\n\r\n", 1)[0].decode("utf-8")
        assert head.startswith("HTTP/1.1 403")
    finally:
        process.terminate()
        process.wait(timeout=5)


def test_spike_config_reports_no_secret():
    process, port = start_server()
    try:
        status, body = request("GET", f"http://127.0.0.1:{port}/spike/config", "test-token")
        assert status == 200
        assert body["has_key"] is True
        assert body["has_secret"] is False
        assert body["secret_preview"] == "missing"
    finally:
        process.terminate()
        process.wait(timeout=5)


def test_env_file_is_loaded():
    with tempfile.TemporaryDirectory() as folder:
        env_file = Path(folder) / ".env"
        env_file.write_text("ALPACA_SYMBOL=FILEONLY\n", encoding="utf-8")
        process, port = start_server(env_file=env_file)
        try:
            status, body = request("GET", f"http://127.0.0.1:{port}/spike/config", "test-token")
            assert status == 200
            assert body["symbol"] == "FILEONLY"
        finally:
            process.terminate()
            process.wait(timeout=5)
