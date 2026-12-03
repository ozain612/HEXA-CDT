import http.client
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "backend" / "spike_server.py"
TOKEN = "test-token"


def start_server():
    process = subprocess.Popen(
        [sys.executable, "-u", str(SERVER), "--token", TOKEN, "--port", "0"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    line = process.stdout.readline().strip()
    if not line.startswith("PORT="):
        stderr = process.stderr.read()
        process.kill()
        raise AssertionError(f"server did not start: {line!r} {stderr!r}")
    return process, int(line.removeprefix("PORT="))


def request(port, method, path, headers=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request(method, path, headers=headers or {})
    response = connection.getresponse()
    body = response.read()
    connection.close()
    return response, body


def test_token_host_and_origin_checks():
    process, port = start_server()
    try:
        response, body = request(port, "GET", "/health", {"X-TDPRT-Token": TOKEN})
        assert response.status == 200, response.status
        assert json.loads(body)["ok"] is True

        response, _ = request(port, "GET", "/health")
        assert response.status == 401

        response, _ = request(
            port,
            "GET",
            "/health",
            {"X-TDPRT-Token": TOKEN, "Host": "evil.example"},
        )
        assert response.status == 403

        response, _ = request(
            port,
            "GET",
            "/health",
            {"X-TDPRT-Token": TOKEN, "Origin": "https://evil.example"},
        )
        assert response.status == 403

        response, _ = request(
            port,
            "GET",
            "/health",
            {"X-TDPRT-Token": TOKEN, "Origin": "http://tauri.localhost"},
        )
        assert response.status == 200
        assert response.getheader("Access-Control-Allow-Origin") == "http://tauri.localhost"

        response, _ = request(
            port,
            "OPTIONS",
            "/health",
            {"Origin": "http://tauri.localhost"},
        )
        assert response.status == 204
        assert response.getheader("Access-Control-Allow-Headers") == (
            "X-TDPRT-Token, Content-Type"
        )
    finally:
        process.terminate()
        process.wait(timeout=5)
