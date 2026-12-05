from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.core import _read_json, _write_json

PRESETS = {
    "openrouter": {"name": "OpenRouter", "base_url": "https://openrouter.ai/api/v1"},
    "groq": {"name": "Groq", "base_url": "https://api.groq.com/openai/v1"},
}

ALLOWED_PLACEHOLDERS = {
    "api_key",
    "model",
    "prompt",
    "system",
    "symbols",
    "from",
    "to",
    "limit",
}

DEFINITION_KEYS = {"name", "base_url", "auth", "endpoints", "response", "models_path"}
AUTH_KEYS = {"header", "prefix", "query"}
ENDPOINT_KEYS = {"method", "path", "query", "body"}
RESPONSE_KEYS = {"text"}


class AiError(Exception):
    pass


def _reject_unknown(data: dict[str, Any], allowed: set[str], name: str) -> None:
    extra = sorted(set(data) - allowed)
    if extra:
        raise ValueError(f"unknown {name} field: {extra[0]}")


def safe_url(value: str) -> str:
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme == "https":
        return value.rstrip("/")
    if parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}:
        return value.rstrip("/")
    raise ValueError("URL must use HTTPS (HTTP is allowed only on localhost)")


def _validate_placeholders(value: Any) -> None:
    if isinstance(value, dict):
        for item in value.values():
            _validate_placeholders(item)
        return
    if isinstance(value, list):
        for item in value:
            _validate_placeholders(item)
        return
    if not isinstance(value, str):
        return
    index = 0
    while True:
        start = value.find("{{", index)
        if start < 0:
            return
        end = value.find("}}", start + 2)
        if end < 0:
            raise ValueError("unclosed placeholder")
        name = value[start + 2 : end].strip()
        if name not in ALLOWED_PLACEHOLDERS:
            raise ValueError(f"unknown placeholder: {name}")
        index = end + 2


def validate_definition(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("definition must be a JSON object")
    _reject_unknown(data, DEFINITION_KEYS, "definition")
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("definition name is required")
    base_url = safe_url(str(data.get("base_url", "")))

    auth = data.get("auth", {"header": "Authorization", "prefix": "Bearer "})
    if not isinstance(auth, dict):
        raise ValueError("auth must be an object")
    _reject_unknown(auth, AUTH_KEYS, "auth")
    if "header" in auth and not isinstance(auth["header"], str):
        raise ValueError("auth header must be text")
    if "prefix" in auth and not isinstance(auth["prefix"], str):
        raise ValueError("auth prefix must be text")
    if "query" in auth and not isinstance(auth["query"], str):
        raise ValueError("auth query must be text")

    endpoints = data.get("endpoints")
    if not isinstance(endpoints, dict) or not endpoints:
        raise ValueError("at least one endpoint is required")
    for endpoint_name, endpoint in endpoints.items():
        if not isinstance(endpoint_name, str) or not endpoint_name.strip():
            raise ValueError("endpoint names must be text")
        if not isinstance(endpoint, dict):
            raise ValueError(f"endpoint {endpoint_name} must be an object")
        _reject_unknown(endpoint, ENDPOINT_KEYS, f"endpoint {endpoint_name}")
        method = str(endpoint.get("method", "GET")).upper()
        if method not in {"GET", "POST"}:
            raise ValueError("endpoint method must be GET or POST")
        path = endpoint.get("path")
        if not isinstance(path, str) or not path.startswith("/"):
            raise ValueError("endpoint path must start with /")
        if "query" in endpoint and not isinstance(endpoint["query"], dict):
            raise ValueError("endpoint query must be an object")
        if "body" in endpoint and not isinstance(endpoint["body"], dict):
            raise ValueError("endpoint body must be an object")
        _validate_placeholders(endpoint)

    response = data.get("response")
    if not isinstance(response, dict):
        raise ValueError("response mapping is required")
    _reject_unknown(response, RESPONSE_KEYS, "response")
    text = response.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("response text path is required")

    models_path = data.get("models_path", "/models")
    if not isinstance(models_path, str) or not models_path.startswith("/"):
        raise ValueError("models_path must start with /")

    return {
        "name": name.strip(),
        "base_url": base_url,
        "auth": auth,
        "endpoints": endpoints,
        "response": response,
        "models_path": models_path,
    }


def _render(value: Any, values: dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {key: _render(item, values) for key, item in value.items()}
    if isinstance(value, list):
        return [_render(item, values) for item in value]
    if isinstance(value, str):
        result = value
        for name, replacement in values.items():
            result = result.replace("{{" + name + "}}", replacement)
        return result
    return value


def _path_value(data: Any, path: str) -> Any:
    current = data
    for part in path.split("."):
        if isinstance(current, list):
            try:
                current = current[int(part)]
            except (IndexError, ValueError):
                return None
        elif isinstance(current, dict):
            current = current.get(part)
        else:
            return None
    return current


def _request_json(
    method: str,
    url: str,
    headers: dict[str, str],
    body: dict[str, Any] | None = None,
    timeout: int = 20,
) -> Any:
    data = None
    headers = dict(headers)
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(2_000_000)
    except urllib.error.HTTPError as error:
        raise AiError(f"provider returned HTTP {error.code}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise AiError("provider unreachable") from error
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as error:
        raise AiError("provider returned invalid JSON") from error


def _auth_headers(provider: "Provider") -> dict[str, str]:
    if not provider.api_key:
        return {}
    return {"Authorization": f"Bearer {provider.api_key}"}


def _custom_values(
    provider: "Provider", prompt: str, system: str = "", model: str = ""
) -> dict[str, str]:
    return {
        "api_key": provider.api_key,
        "model": model or provider.model,
        "prompt": prompt,
        "system": system,
        "symbols": "",
        "from": "",
        "to": "",
        "limit": "10",
    }


def execute_definition(
    definition: dict[str, Any],
    values: dict[str, str],
    timeout: int = 20,
) -> dict[str, Any]:
    clean = validate_definition(definition)
    endpoints = clean["endpoints"]
    endpoint_name = "chat" if "chat" in endpoints else next(iter(endpoints))
    endpoint = endpoints[endpoint_name]
    base_url = clean["base_url"]
    path = _render(endpoint["path"], values)
    url = base_url + path
    query = _render(endpoint.get("query", {}), values)
    auth = clean["auth"]
    if "query" in auth:
        query = dict(query)
        query[str(auth["query"])] = values.get("api_key", "")
    if query:
        url += "?" + urllib.parse.urlencode(query)
    headers: dict[str, str] = {}
    if "header" in auth and values.get("api_key"):
        headers[str(auth["header"])] = str(auth.get("prefix", "")) + values["api_key"]
    body = _render(endpoint.get("body"), values) if "body" in endpoint else None
    response = _request_json(
        str(endpoint.get("method", "GET")).upper(), url, headers, body, timeout
    )
    text = _path_value(response, clean["response"]["text"])
    if text is None:
        raise AiError("response mapping did not find the reply text")
    shown_headers = {
        name: ("[redacted]" if "authorization" in name.lower() else value)
        for name, value in headers.items()
    }
    return {
        "text": str(text),
        "request": {
            "method": str(endpoint.get("method", "GET")).upper(),
            "url": url.split("?")[0],
            "headers": shown_headers,
        },
    }


@dataclass
class Provider:
    id: str
    name: str
    base_url: str
    api_key: str = ""
    model: str = ""
    preset: str | None = None
    definition: dict[str, Any] | None = None

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "base_url": self.base_url,
            "model": self.model,
            "preset": self.preset,
            "key_set": bool(self.api_key),
            "key_preview": "saved" if self.api_key else "not set",
            "definition": self.definition,
        }

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "base_url": self.base_url,
            "api_key": self.api_key,
            "model": self.model,
            "preset": self.preset,
            "definition": self.definition,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Provider":
        if not isinstance(data, dict):
            raise ValueError("provider must be an object")
        provider_id = str(data.get("id", "")).strip()
        name = str(data.get("name", "")).strip()
        if not provider_id or not name:
            raise ValueError("provider id and name are required")
        base_url = safe_url(str(data.get("base_url", "")))
        definition = data.get("definition")
        if definition is not None:
            definition = validate_definition(definition)
        return cls(
            id=provider_id,
            name=name,
            base_url=base_url,
            api_key=str(data.get("api_key", "")),
            model=str(data.get("model", "")),
            preset=data.get("preset"),
            definition=definition,
        )


class ProviderStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> tuple[list[Provider], str | None]:
        data = _read_json(self.path)
        providers = []
        for item in data.get("providers", []):
            try:
                providers.append(Provider.from_json(item))
            except (TypeError, ValueError):
                continue
        selected = data.get("selected_id")
        return providers, selected if isinstance(selected, str) else None

    def save(self, providers: list[Provider], selected_id: str | None) -> None:
        _write_json(
            self.path,
            {
                "providers": [provider.to_json() for provider in providers],
                "selected_id": selected_id,
            },
        )


def chat(
    provider: Provider,
    messages: list[dict[str, str]],
    response_format: dict[str, Any] | None = None,
    timeout: int = 20,
) -> str:
    if provider.definition is not None:
        prompt = messages[-1]["content"] if messages else ""
        system = messages[0]["content"] if len(messages) > 1 else ""
        result = execute_definition(
            provider.definition,
            _custom_values(provider, prompt, system),
            timeout=timeout,
        )
        return result["text"]

    body: dict[str, Any] = {
        "model": provider.model,
        "messages": messages,
        "temperature": 0,
    }
    if response_format is not None:
        body["response_format"] = response_format
    response = _request_json(
        "POST",
        provider.base_url + "/chat/completions",
        _auth_headers(provider),
        body,
        timeout,
    )
    try:
        content = response["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        raise AiError("provider reply has no text") from error
    return str(content)


def _strip_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        first_newline = text.find("\n")
        if first_newline >= 0:
            text = text[first_newline + 1 :]
        if text.endswith("```"):
            text = text[:-3]
    return text.strip()


def check_provider(
    provider: Provider,
    messages: list[dict[str, str]],
    schema: dict[str, Any],
    caller: Any | None = None,
) -> dict[str, Any]:
    modes = [
        (
            "strict schema",
            {
                "type": "json_schema",
                "json_schema": {"name": "tdprt_rule", "strict": True, "schema": schema},
            },
        ),
        ("JSON mode", {"type": "json_object"}),
        ("prompt only", None),
    ]
    if provider.definition is not None:
        modes = modes[-1:]
    tried: list[str] = []
    for name, response_format in modes:
        tried.append(name)
        try:
            raw = (
                caller(messages, response_format)
                if caller is not None
                else chat(provider, messages, response_format)
            )
            data = json.loads(_strip_fence(raw))
        except (AiError, TypeError, ValueError):
            continue
        if isinstance(data, dict) and data.get("status"):
            return {"ok": True, "mode": name, "sample": data}
    return {"ok": False, "mode": None, "tried": tried}


def check_definition(
    definition: dict[str, Any],
    api_key: str,
    model: str = "",
    prompt: str = 'Return {"status":"ok"} as JSON.',
) -> dict[str, Any]:
    clean = validate_definition(definition)
    provider = Provider(
        id="editor",
        name=clean["name"],
        base_url=clean["base_url"],
        api_key=api_key,
        model=model,
        definition=clean,
    )
    result = execute_definition(
        clean,
        _custom_values(provider, prompt, "Return one small JSON object.", model),
    )
    return {
        "ok": True,
        "request": result["request"],
        "text": result["text"][:2000],
    }


def list_models(provider: Provider) -> list[str]:
    path = "/models"
    if provider.definition is not None:
        path = provider.definition.get("models_path", "/models")
    response = _request_json(
        "GET", provider.base_url + path, _auth_headers(provider), timeout=20
    )
    data = response.get("data") if isinstance(response, dict) else None
    if not isinstance(data, list):
        raise AiError("provider returned no model list")
    models = sorted(
        str(item["id"])
        for item in data
        if isinstance(item, dict) and item.get("id")
    )
    if not models:
        raise AiError("provider returned an empty model list")
    return models
