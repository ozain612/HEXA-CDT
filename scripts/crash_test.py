"""Repeatable crash test for the paper bot: kill it between send and fill.

Each run starts the bot worker as a child process against a fake broker whose
orders, fills and submit history live on disk. The child is hard-killed at a
fixed offset, then a clean restart must settle the order: exactly one order at
the broker, one client order ID, the rule executed, no pending order left.

Run: python scripts/crash_test.py            (10 offsets)
     python scripts/crash_test.py --runs 3
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.core import ActivityLog, SafetyLimits, _read_json, _write_json  # noqa: E402
from backend.rules import Bar, Rule  # noqa: E402
from backend.rules_store import RuleStore  # noqa: E402
from bot.execution import (  # noqa: E402
    BrokerOrder,
    Executor,
    PendingOrderStore,
)
from bot.loop import BotLoop  # noqa: E402

RULE = {
    "id": "r_0001",
    "symbol": "NVDA",
    "condition": {
        "against": "avg_price_window",
        "window_minutes": 5,
        "min_increase_pct": "1",
    },
    "action": {"side": "buy", "notional_usd": "5"},
}
FILL_SECONDS = 2.0
OFFSETS = [0.05, 0.2, 0.4, 0.7, 1.0, 1.3, 1.6, 1.9, 2.2, 2.6]


class FakeMarket:
    def quote(self, symbol: str) -> dict:
        return {"price": 102.0, "age_seconds": 0.5, "stale": False}

    def bars(self, symbol: str, minutes: int) -> list[Bar]:
        now = datetime.now(UTC).replace(second=0, microsecond=0)
        return [
            Bar(
                symbol=symbol,
                start=now - timedelta(minutes=5) + timedelta(minutes=index),
                open=100,
                high=100,
                low=100,
                close=100,
            )
            for index in range(5)
        ]


class FileBroker:
    """A fake broker whose state survives a hard kill because it is on disk."""

    def __init__(self, path: Path, fill_seconds: float = FILL_SECONDS):
        self.path = Path(path)
        self.fill_seconds = fill_seconds

    def submit_buy(self, request) -> BrokerOrder:
        data = _read_json(self.path)
        orders = data.setdefault("orders", {})
        data.setdefault("submits", []).append(str(request.client_order_id))
        if request.client_order_id not in orders:
            orders[request.client_order_id] = {
                "state": "new",
                "seed": len(data["submits"]),
                "fill_at": (
                    datetime.now(UTC) + timedelta(seconds=self.fill_seconds)
                ).isoformat(),
            }
            _write_json(self.path, data)
        return self._order(request.client_order_id, orders[request.client_order_id])

    def get_order(self, client_order_id: str) -> BrokerOrder | None:
        data = _read_json(self.path)
        order = data.get("orders", {}).get(client_order_id)
        if order is None:
            return None
        if order["state"] == "new":
            if datetime.now(UTC) >= datetime.fromisoformat(order["fill_at"]):
                order["state"] = "filled"
                _write_json(self.path, data)
        return self._order(client_order_id, order)

    def _order(self, client_order_id: str, order: dict) -> BrokerOrder:
        filled = order["state"] == "filled"
        return BrokerOrder(
            client_order_id=client_order_id,
            order_id=f"fake-{order['seed']}",
            state=order["state"],
            filled_qty=Decimal("0.05") if filled else Decimal("0"),
            filled_avg_price=Decimal("102") if filled else None,
        )


def _loop(data_dir: Path, broker: FileBroker) -> BotLoop:
    rules = RuleStore(data_dir / "rules.json")
    activity = ActivityLog(data_dir / "activity.jsonl")
    executor = Executor(
        rules,
        PendingOrderStore(data_dir / "pending_orders.json"),
        broker,
        activity,
    )
    return BotLoop(
        rules,
        executor,
        FakeMarket(),
        activity,
        state=lambda: str(_read_json(data_dir / "state.json").get("state", "paused")),
        limits=SafetyLimits,
        account=lambda: True,
    )


def _seed(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    RuleStore(data_dir / "rules.json").save([Rule.from_json(RULE).to_json()])
    _write_json(data_dir / "state.json", {"state": "running"})
    _write_json(data_dir / "settings.json", {"max_order_size": "500"})
    (data_dir / "activity.jsonl").write_text("", encoding="utf-8")


def _worker(data_dir: Path) -> int:
    loop = _loop(data_dir, FileBroker(data_dir / "broker.json"))
    loop.reconcile()
    while True:
        loop.tick()
        time.sleep(0.2)


def _activity(data_dir: Path) -> list[dict]:
    events = []
    for line in (data_dir / "activity.jsonl").read_text(encoding="utf-8").splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return events


def _restart_and_settle(data_dir: Path) -> None:
    loop = _loop(data_dir, FileBroker(data_dir / "broker.json"))
    loop.reconcile()
    pending = PendingOrderStore(data_dir / "pending_orders.json")
    deadline = time.monotonic() + FILL_SECONDS + 5
    while time.monotonic() < deadline:
        loop.tick()
        if not pending.all():
            return
        time.sleep(0.25)


def _problems(data_dir: Path) -> list[str]:
    broker = _read_json(data_dir / "broker.json")
    orders = broker.get("orders", {})
    submits = broker.get("submits", [])
    sent = [item for item in _activity(data_dir) if item.get("message") == "order sent"]
    sent_ids = {
        str(item.get("data", {}).get("client_order_id")) for item in sent
    }
    rules = RuleStore(data_dir / "rules.json").load()
    pending = PendingOrderStore(data_dir / "pending_orders.json").all()

    problems = []
    if len(orders) != 1:
        problems.append(f"{len(orders)} order(s) at the broker")
    if len(set(submits)) > 1:
        problems.append(f"{len(set(submits))} client order ids submitted")
    if set(orders) != sent_ids:
        problems.append("sent id does not match the broker order")
    if pending:
        problems.append(f"{len(pending)} pending order(s) left")
    if [item.get("status") for item in rules] != ["executed"]:
        problems.append("rule is not marked executed")
    return problems


def _phase(data_dir: Path) -> str:
    broker = _read_json(data_dir / "broker.json")
    orders = broker.get("orders", {})
    if not broker.get("submits"):
        return "before send"
    if any(order.get("state") == "new" for order in orders.values()):
        return "before fill"
    return "after fill"


def run_once(index: int, offset: float, base: Path) -> bool:
    data_dir = base / f"run{index:02d}"
    _seed(data_dir)
    child = subprocess.Popen(
        [sys.executable, str(Path(__file__)), "--worker", "--data-dir", str(data_dir)],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(offset)
    child.kill()
    child.wait(timeout=10)
    phase = _phase(data_dir)
    _restart_and_settle(data_dir)
    problems = _problems(data_dir)
    label = f"run {index:02d} kill@{offset:.2f}s ({phase}):"
    if problems:
        print(f"{label} FAIL: " + "; ".join(problems))
        return False
    print(f"{label} PASS (one order, one id, filled, no pending)")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Kill the paper bot between send and fill")
    parser.add_argument("--runs", type=int, default=len(OFFSETS))
    parser.add_argument("--data-dir", help="scratch folder (default: a temp folder)")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.worker:
        return _worker(Path(args.data_dir))

    runs = max(1, min(args.runs, len(OFFSETS)))
    base = Path(args.data_dir) if args.data_dir else Path(
        tempfile.mkdtemp(prefix="tdprt-crash-")
    )
    print(f"crash test folder: {base}")
    passed = True
    for index in range(runs):
        passed = run_once(index + 1, OFFSETS[index], base) and passed
    results = "PASS" if passed else "FAIL"
    print(f"Result: {results} ({runs} run(s))")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
