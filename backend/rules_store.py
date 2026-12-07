from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

from backend.rules import Rule

SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,9}$")


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, indent=2, default=str) + "\n", encoding="utf-8")
    last_error: OSError | None = None
    for _ in range(5):
        try:
            os.replace(temp, path)
            return
        except PermissionError as error:
            last_error = error
            time.sleep(0.05)
    if last_error is not None:
        raise last_error


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


class AssetStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.assets = self._load()

    def _load(self) -> list[dict[str, str]]:
        data = _read_json(self.path)
        result: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in data.get("assets", []):
            if not isinstance(item, dict):
                continue
            symbol = str(item.get("symbol", "")).strip().upper()
            asset_class = str(item.get("asset_class", "stock"))
            if not SYMBOL_RE.match(symbol) or symbol in seen:
                continue
            if asset_class != "stock":
                continue
            seen.add(symbol)
            result.append({"symbol": symbol, "asset_class": asset_class})
        return result

    def save(self) -> None:
        _atomic_write_json(self.path, {"assets": self.assets})

    def validate(self, symbol: str, asset_class: str = "stock") -> str:
        symbol = symbol.strip().upper()
        if not SYMBOL_RE.match(symbol):
            raise ValueError("symbol must be 1-10 letters, numbers, dots or dashes")
        if asset_class == "crypto":
            raise ValueError("crypto is not supported yet")
        if asset_class != "stock":
            raise ValueError("asset_class must be stock")
        if any(item["symbol"] == symbol for item in self.assets):
            raise ValueError("asset is already in the asset box")
        return symbol

    def add(self, symbol: str, asset_class: str = "stock") -> list[dict[str, str]]:
        symbol = self.validate(symbol, asset_class)
        self.assets.append({"symbol": symbol, "asset_class": asset_class})
        self.save()
        return self.assets

    def remove(self, symbol: str) -> list[dict[str, str]]:
        symbol = symbol.strip().upper()
        self.assets = [item for item in self.assets if item["symbol"] != symbol]
        self.save()
        return self.assets


class RuleStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> list[dict[str, Any]]:
        data = _read_json(self.path)
        rules: list[dict[str, Any]] = []
        for item in data.get("rules", []):
            try:
                rules.append(Rule.from_json(item).to_json())
            except (TypeError, ValueError):
                continue
        return rules

    def raw(self) -> str:
        return json.dumps({"rules": self.load()}, indent=2) + "\n"

    def save(self, rules: list[dict[str, Any]]) -> None:
        _atomic_write_json(self.path, {"rules": rules})

    def validate_raw(self, text: str) -> list[dict[str, Any]]:
        try:
            data = json.loads(text)
        except ValueError as error:
            raise ValueError("Rules (Raw) is not valid JSON") from error
        if not isinstance(data, dict):
            raise ValueError("Rules (Raw) must be a JSON object")
        extra = sorted(set(data) - {"rules"})
        if extra:
            raise ValueError(f"unknown top-level field: {extra[0]}")
        items = data.get("rules")
        if not isinstance(items, list):
            raise ValueError("Rules (Raw) needs a rules list")
        rules: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("each rule must be a JSON object")
            rule = Rule.from_json(item)
            if rule.id in seen:
                raise ValueError("rule ids must be unique")
            seen.add(rule.id)
            rules.append(rule.to_json())
        return rules

    def save_raw(self, text: str) -> list[dict[str, Any]]:
        rules = self.validate_raw(text)
        self.save(rules)
        return rules

    def next_id(self) -> str:
        numbers = []
        for rule in self.load():
            match = re.fullmatch(r"r_(\d+)", str(rule.get("id", "")))
            if match:
                numbers.append(int(match.group(1)))
        return f"r_{max(numbers, default=0) + 1:04d}"

    def add(self, rule: dict[str, Any]) -> list[dict[str, Any]]:
        candidate = Rule.from_json(rule)
        rules = self.load()
        if any(item["id"] == candidate.id for item in rules):
            raise ValueError("rule id already exists")
        rules.append(candidate.to_json())
        self.save(rules)
        return rules

    def update(self, rule_id: str, rule: dict[str, Any]) -> list[dict[str, Any]]:
        candidate = Rule.from_json(rule)
        rules = self.load()
        for index, item in enumerate(rules):
            if item["id"] == rule_id:
                rules[index] = candidate.to_json()
                self.save(rules)
                return rules
        raise ValueError("rule not found")

    def delete(self, rule_id: str) -> list[dict[str, Any]]:
        rules = self.load()
        remaining = [item for item in rules if item["id"] != rule_id]
        if len(remaining) == len(rules):
            raise ValueError("rule not found")
        self.save(remaining)
        return remaining
