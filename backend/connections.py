from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from backend.core import _read_json, _write_json


@dataclass
class AlpacaKeys:
    key_id: str = ""
    secret: str = ""
    paper: bool = True

    def public(self) -> dict[str, object]:
        return {
            "key_set": bool(self.key_id),
            "secret_set": bool(self.secret),
            "paper": self.paper,
            "key_preview": "saved" if self.key_id else "not set",
        }

    def to_json(self) -> dict[str, object]:
        return {"key_id": self.key_id, "secret": self.secret, "paper": self.paper}


class AlpacaKeyStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> AlpacaKeys:
        data = _read_json(self.path)
        return AlpacaKeys(
            key_id=str(data.get("key_id", "")),
            secret=str(data.get("secret", "")),
            paper=bool(data.get("paper", True)),
        )

    def save(self, keys: AlpacaKeys) -> None:
        _write_json(self.path, keys.to_json())

    def apply(self, keys: AlpacaKeys) -> None:
        if keys.key_id and not os.environ.get("ALPACA_API_KEY"):
            os.environ["ALPACA_API_KEY"] = keys.key_id
        if keys.secret and not os.environ.get("ALPACA_API_SECRET"):
            os.environ["ALPACA_API_SECRET"] = keys.secret
        if not os.environ.get("ALPACA_PAPER"):
            os.environ["ALPACA_PAPER"] = "true" if keys.paper else "false"
