import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.ai import (
    AiError,
    Provider,
    check_definition,
    check_provider,
    list_models,
    validate_definition,
)
from backend.parser import RULE_SCHEMA, parse_sentence


class Handler(BaseHTTPRequestHandler):
    mode = "ok"
    expected_key = "good"

    def log_message(self, format, *args):
        return

    def _send(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != "/v1/models":
            self._send(404, {"error": "not found"})
            return
        if self.headers.get("Authorization") != f"Bearer {self.expected_key}":
            self._send(401, {"error": "bad key"})
            return
        if self.mode == "empty":
            self._send(200, {"data": []})
            return
        self._send(200, {"data": [{"id": "m2"}, {"id": "m1"}]})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.headers.get("Authorization") != f"Bearer {self.expected_key}":
            self._send(401, {"error": "bad key"})
            return
        response_format = body.get("response_format") or {}
        if self.mode == "fallback" and response_format.get("type") in {
            "json_schema",
            "json_object",
        }:
            self._send(400, {"error": "unsupported"})
            return
        content = json.dumps({"status": "needs_clarification", "question": "Which one?"})
        if self.mode == "malformed":
            content = "not json"
        self._send(200, {"choices": [{"message": {"content": content}}]})


@pytest.fixture
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/v1"
    httpd.shutdown()
    thread.join(timeout=5)


def provider(server, key="good", model="m1"):
    return Provider(id="p", name="Mock", base_url=server, api_key=key, model=model)


def test_model_list_and_bad_key(server):
    assert list_models(provider(server)) == ["m1", "m2"]

    with pytest.raises(AiError, match="HTTP 401"):
        list_models(provider(server, key="bad"))


def test_empty_model_list(server):
    Handler.mode = "empty"
    try:
        with pytest.raises(AiError, match="empty"):
            list_models(provider(server))
    finally:
        Handler.mode = "ok"


def test_test_provider_falls_back_to_prompt_only(server):
    Handler.mode = "fallback"
    try:
        result = check_provider(
            provider(server),
            [{"role": "user", "content": "Buy $100 of NVDA."}],
            RULE_SCHEMA,
        )
    finally:
        Handler.mode = "ok"
    assert result["ok"] is True
    assert result["mode"] == "prompt only"


def test_malformed_output_is_error_not_saved(server):
    Handler.mode = "malformed"
    try:
        result = parse_sentence(
            "Buy $100 of NVDA when it is 1% above its 5-minute average.",
            provider(server),
            [{"symbol": "NVDA", "asset_class": "stock"}],
        )
    finally:
        Handler.mode = "ok"
    assert result.status == "error"
    assert "valid JSON" in result.message


def test_definition_is_declarative_and_https_or_localhost(server):
    with pytest.raises(ValueError, match="unknown placeholder"):
        validate_definition(
            {
                "name": "Bad",
                "base_url": "https://example.com",
                "endpoints": {
                    "chat": {
                        "method": "POST",
                        "path": "/chat",
                        "body": {"prompt": "{{exec}}"},
                    }
                },
                "response": {"text": "text"},
            }
        )

    with pytest.raises(ValueError, match="HTTPS"):
        validate_definition(
            {
                "name": "Bad",
                "base_url": "http://example.com",
                "endpoints": {"chat": {"method": "POST", "path": "/chat"}},
                "response": {"text": "text"},
            }
        )

    result = check_definition(
        {
            "name": "Local",
            "base_url": server,
            "endpoints": {
                "chat": {
                    "method": "POST",
                    "path": "/chat/completions",
                    "body": {
                        "model": "{{model}}",
                        "messages": [{"role": "user", "content": "{{prompt}}"}],
                    },
                }
            },
            "response": {"text": "choices.0.message.content"},
        },
        "good",
        "m1",
    )
    assert result["ok"] is True
    assert "good" not in json.dumps(result)
