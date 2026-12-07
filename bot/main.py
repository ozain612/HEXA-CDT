"""Run the bot as its own process against the shared backend and data folder."""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from backend.connections import AlpacaKeyStore
from backend.core import ActivityLog, SettingsStore, _read_json
from backend.rules import Bar
from backend.rules_store import RuleStore
from backend.spike_server import load_env
from bot.broker import AlpacaBroker
from bot.execution import Executor, PendingOrderStore
from bot.loop import BotLoop, bars_from_rows


class BackendMarket:
    def __init__(self, base_url: str, token: str, timeout: float = 5.0):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _get(self, path: str) -> dict:
        request = urllib.request.Request(
            self.base_url + path, headers={"X-TDPRT-Token": self.token}
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def quote(self, symbol: str) -> dict:
        try:
            return self._get(f"/api/market/quote/{symbol}")
        except Exception:  # noqa: BLE001 - a missing quote is treated as stale
            return {"price": None, "stale": True, "age_seconds": None}

    def bars(self, symbol: str, minutes: int) -> list[Bar]:
        try:
            data = self._get(f"/api/market/bars/{symbol}?minutes={minutes}")
        except Exception:  # noqa: BLE001 - evaluate_rule reports missing bars
            return []
        rows = data.get("bars", []) if isinstance(data, dict) else []
        return bars_from_rows(symbol, rows)

    def account_ready(self) -> bool:
        try:
            data = self._get("/api/state")
        except Exception:  # noqa: BLE001 - a missing account is treated as unavailable
            return False
        account = data.get("account") if isinstance(data, dict) else None
        return isinstance(account, dict) and account.get("fresh") is True


def _state(data_dir: Path):
    def read() -> str:
        return str(_read_json(data_dir / "state.json").get("state", "paused"))

    return read


def _limits(data_dir: Path):
    store = SettingsStore(data_dir / "settings.json")

    def read():
        return store.load().limits

    return read


def main() -> int:
    parser = argparse.ArgumentParser(description="TDPRT bot process (paper only)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("TDPRT_PORT", 0)))
    parser.add_argument("--token", default=os.environ.get("TDPRT_TOKEN", ""))
    parser.add_argument("--data-dir", help="settings, state and activity directory")
    parser.add_argument("--env-file", help="optional .env file")
    args = parser.parse_args()

    if not args.port or not args.token:
        parser.error("--port and --token are required (or set TDPRT_PORT/TDPRT_TOKEN)")

    load_env(args.env_file)

    from backend.main import default_data_dir

    data_dir = Path(args.data_dir) if args.data_dir else default_data_dir(args.env_file)
    settings = SettingsStore(data_dir / "settings.json").load()
    keys = AlpacaKeyStore(data_dir / "secrets.json")
    saved = keys.load()
    keys.apply(saved)

    if settings.trading_mode != "paper" or not saved.paper:
        print("live mode is not enabled in this build; use paper", file=sys.stderr)
        return 2
    if not os.environ.get("ALPACA_API_KEY") or not os.environ.get("ALPACA_API_SECRET"):
        print("no Alpaca paper key saved in Settings or .env", file=sys.stderr)
        return 2

    activity = ActivityLog(data_dir / "activity.jsonl")
    rules = RuleStore(data_dir / "rules.json")
    activity.append(
        "safety",
        "bot started",
        {
            "trading_mode": settings.trading_mode,
            "state": "running" if rules.any_running() else "paused",
        },
    )
    pending = PendingOrderStore(data_dir / "pending_orders.json")
    broker = AlpacaBroker.paper(
        os.environ["ALPACA_API_KEY"], os.environ["ALPACA_API_SECRET"]
    )
    executor = Executor(rules, pending, broker, activity)
    market = BackendMarket(f"http://127.0.0.1:{args.port}", args.token)
    loop = BotLoop(
        rules,
        executor,
        market,
        activity,
        state=_state(data_dir),
        limits=_limits(data_dir),
        account=market.account_ready,
        clock=lambda: datetime.now(UTC),
    )

    stop = threading.Event()
    print(f"bot running on paper, data {data_dir}", flush=True)
    try:
        loop.run(stop)
    except KeyboardInterrupt:
        stop.set()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
