from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from backend.core import ActivityLog, SafetyLimits
from backend.rules import Bar, Rule
from backend.rules_store import RuleStore
from bot.execution import BrokerOrder, Executor, PendingOrderStore
from bot.loop import BotLoop, account_blocks
from bot.main import _state

NOW = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)


def _rule(**overrides):
    data = {
        "id": "r_0001",
        "symbol": "NVDA",
        "condition": {
            "against": "avg_price_window",
            "window_minutes": 5,
            "min_increase_pct": 1,
        },
        "action": {"side": "buy", "notional_usd": 100},
    }
    data.update(overrides)
    return Rule.from_json(data)


def _schedule_rule(now=NOW, interval=1, count=5, **overrides):
    data = {
        "id": "r_0002",
        "type": "schedule",
        "symbol": "NVDA",
        "asset_class": "stock",
        "mode": "once",
        "schedule": {
            "interval_minutes": interval,
            "buy_count": count,
            "buys_done": 0,
            "next_at": now.isoformat(),
            "expires_at": (now + timedelta(minutes=interval * count)).isoformat(),
        },
        "action": {"side": "buy", "notional_usd": 1},
    }
    data.update(overrides)
    return Rule.from_json(data)


def _bars(symbol="NVDA"):
    return [
        Bar(
            symbol=symbol,
            start=datetime(2026, 12, 7, 14, minute, tzinfo=UTC),
            open=100,
            high=100,
            low=100,
            close=100,
        )
        for minute in (55, 56, 57, 58, 59)
    ]


class FakeMarket:
    def __init__(self, price=102.0, age=1.0, stale=False, rows=None):
        self.price = price
        self.age = age
        self.stale = stale
        self.rows = rows if rows is not None else _bars()

    def quote(self, symbol):
        return {"price": self.price, "age_seconds": self.age, "stale": self.stale}

    def bars(self, symbol, minutes):
        return self.rows


class FakeBroker:
    def __init__(self, state="filled"):
        self.state = state
        self.requests = []
        self.known = {}

    def submit_buy(self, request):
        self.requests.append(request)
        order = BrokerOrder(
            client_order_id=request.client_order_id,
            order_id=f"b-{len(self.requests)}",
            state=self.state,
            filled_qty=Decimal("1") if self.state == "filled" else Decimal("0"),
            filled_avg_price=Decimal("150") if self.state == "filled" else None,
            reason=None if self.state == "filled" else "no buying power",
        )
        self.known[request.client_order_id] = order
        return order

    def get_order(self, client_order_id):
        return self.known.get(client_order_id)


def _setup(
    tmp_path,
    market,
    *,
    rule=None,
    limits=None,
    state="running",
    broker=None,
    account=None,
    clock=lambda: NOW,
):
    rule = rule or _rule()
    rules = RuleStore(tmp_path / "rules.json")
    rules.save([rule.to_json()])
    activity = ActivityLog(tmp_path / "activity.jsonl")
    broker = broker or FakeBroker()
    executor = Executor(
        rules,
        PendingOrderStore(tmp_path / "pending_orders.json"),
        broker,
        activity,
        clock=clock,
    )
    loop = BotLoop(
        rules,
        executor,
        market,
        activity,
        state=lambda: state,
        limits=lambda: limits or SafetyLimits(),
        account=account or (lambda: True),
        clock=clock,
    )
    return loop, rules, activity, broker


def test_once_rule_places_one_paper_order_and_turns_red(tmp_path):
    loop, rules, activity, broker = _setup(tmp_path, FakeMarket())

    loop.tick()
    loop.tick()

    assert len(broker.requests) == 1
    saved = rules.load()[0]
    assert saved["status"] == "executed"
    assert saved["executed_at"]
    assert "order filled" in [item["message"] for item in activity.read()]


def test_order_sent_records_the_quote_age(tmp_path):
    loop, _, activity, broker = _setup(tmp_path, FakeMarket(age=2.5))

    loop.tick()

    sent = [item for item in activity.read() if item["message"] == "order sent"]
    assert sent[0]["data"]["age_seconds"] == 2.5


def test_stale_quote_blocks_the_order_and_logs_waiting_once(tmp_path):
    loop, rules, activity, broker = _setup(tmp_path, FakeMarket(stale=True))

    loop.tick()
    loop.tick()

    assert broker.requests == []
    assert rules.load()[0]["status"] == "active"
    waiting = [item for item in activity.read() if item["kind"] == "waiting"]
    assert len(waiting) == 1


def test_paused_bot_evaluates_nothing(tmp_path):
    loop, _, _, broker = _setup(tmp_path, FakeMarket(), state="paused")

    result = loop.tick()

    assert result.evaluated == 0
    assert broker.requests == []


def test_unreadable_state_file_keeps_the_bot_paused(tmp_path):
    (tmp_path / "state.json").write_text("not json", encoding="utf-8")
    loop, _, _, broker = _setup(tmp_path, FakeMarket(), state="running")
    loop.state = _state(tmp_path)

    result = loop.tick()

    assert _state(tmp_path)() == "paused"
    assert result.evaluated == 0
    assert broker.requests == []


def test_state_read_error_stops_before_any_order(tmp_path):
    loop, _, _, broker = _setup(tmp_path, FakeMarket())

    def broken_state():
        raise RuntimeError("state directory is gone")

    loop.state = broken_state
    with pytest.raises(RuntimeError):
        loop.tick()
    assert broker.requests == []


def test_max_order_size_marks_failed_without_submitting(tmp_path):
    loop, rules, activity, broker = _setup(
        tmp_path, FakeMarket(), limits=SafetyLimits(max_order_size=Decimal("50"))
    )

    loop.tick()

    assert broker.requests == []
    assert rules.load()[0]["status"] == "failed"
    reasons = [item["data"].get("reason") for item in activity.read()]
    assert "above the maximum order size" in reasons


def test_max_order_size_uses_the_share_estimate(tmp_path):
    loop, rules, _, broker = _setup(
        tmp_path,
        FakeMarket(price=300),
        rule=_rule(action={"side": "buy", "quantity_shares": 2}),
        limits=SafetyLimits(max_order_size=Decimal("500")),
    )

    loop.tick()

    assert broker.requests == []
    assert rules.load()[0]["status"] == "failed"


def test_share_order_sends_quantity_and_keeps_the_estimate(tmp_path):
    loop, rules, _, broker = _setup(
        tmp_path,
        FakeMarket(price=249),
        rule=_rule(action={"side": "buy", "quantity_shares": 2}),
        limits=SafetyLimits(max_order_size=Decimal("500")),
    )

    loop.tick()

    assert len(broker.requests) == 1
    request = broker.requests[0]
    assert request.quantity == Decimal("2")
    assert request.notional == Decimal("498")
    assert rules.load()[0]["status"] == "executed"


def test_missing_account_data_blocks_a_buy_and_logs_waiting_once(tmp_path):
    loop, rules, activity, broker = _setup(
        tmp_path, FakeMarket(), account=lambda: False
    )

    first = loop.tick()
    second = loop.tick()

    assert first.evaluated == 1
    assert broker.requests == []
    assert rules.load()[0]["status"] == "active"
    assert first.waiting is True
    assert second.waiting is True
    waiting = [item for item in activity.read() if item["kind"] == "waiting"]
    assert [item["message"] for item in waiting] == ["account data unavailable"]


def test_account_data_recovery_lets_the_buy_go_through(tmp_path):
    ready = {"value": False}
    loop, rules, activity, broker = _setup(
        tmp_path, FakeMarket(), account=lambda: ready["value"]
    )

    loop.tick()
    assert broker.requests == []

    ready["value"] = True
    loop.tick()

    assert len(broker.requests) == 1
    assert rules.load()[0]["status"] == "executed"


def test_account_data_never_blocks_a_sell():
    assert account_blocks("sell", False) is False
    assert account_blocks("sell", True) is False
    assert account_blocks("buy", False) is True
    assert account_blocks("buy", True) is False


def test_schedule_buys_once_a_minute_and_stops_after_five(tmp_path):
    now = {"value": NOW}
    loop, rules, _, broker = _setup(
        tmp_path,
        FakeMarket(),
        rule=_schedule_rule(),
        clock=lambda: now["value"],
    )

    for expected in range(1, 6):
        loop.tick()
        saved = rules.load()[0]
        assert len(broker.requests) == expected
        assert saved["schedule"]["buys_done"] == expected
        assert saved["status"] == ("executed" if expected == 5 else "active")
        if expected < 5:
            now["value"] += timedelta(minutes=1)

    assert [item.notional for item in broker.requests] == [Decimal("1")] * 5
    assert len({item.client_order_id for item in broker.requests}) == 5


def test_schedule_skips_missed_slots_after_a_pause(tmp_path):
    now = {"value": NOW}
    loop, rules, activity, broker = _setup(
        tmp_path,
        FakeMarket(),
        rule=_schedule_rule(),
        clock=lambda: now["value"],
    )

    loop.tick()
    now["value"] += timedelta(minutes=3)
    loop.tick()

    saved = rules.load()[0]
    assert len(broker.requests) == 2
    assert saved["schedule"]["buys_done"] == 2
    assert saved["schedule"]["skipped"] == 2
    assert saved["schedule"]["next_at"] == (NOW + timedelta(minutes=4)).isoformat()
    skipped = [
        item for item in activity.read() if item["message"] == "schedule skipped"
    ]
    assert skipped[-1]["data"]["count"] == 2


def test_schedule_expires_instead_of_buying_at_the_boundary(tmp_path):
    now = {"value": NOW}
    loop, rules, _, broker = _setup(
        tmp_path,
        FakeMarket(),
        rule=_schedule_rule(),
        clock=lambda: now["value"],
    )

    loop.tick()
    now["value"] += timedelta(minutes=5)
    loop.tick()

    saved = rules.load()[0]
    assert len(broker.requests) == 1
    assert saved["status"] == "expired"
    assert saved["schedule"]["next_at"] is None
    assert saved["schedule"]["skipped"] == 4


def test_schedule_does_not_buy_before_its_next_time(tmp_path):
    now = {"value": NOW}
    loop, rules, _, broker = _setup(
        tmp_path,
        FakeMarket(),
        rule=_schedule_rule(),
        clock=lambda: now["value"],
    )

    loop.tick()
    now["value"] += timedelta(seconds=59)
    loop.tick()

    assert len(broker.requests) == 1
    assert rules.load()[0]["schedule"]["buys_done"] == 1


def test_expired_schedule_never_catches_up(tmp_path):
    now = {"value": NOW}
    loop, rules, activity, broker = _setup(
        tmp_path,
        FakeMarket(),
        rule=_schedule_rule(),
        clock=lambda: now["value"],
    )

    loop.tick()
    now["value"] += timedelta(minutes=6)
    loop.tick()

    assert len(broker.requests) == 1
    saved = rules.load()[0]
    assert saved["status"] == "expired"
    assert saved["schedule"]["skipped"] == 4
    assert "schedule expired" in [item["message"] for item in activity.read()]


def test_schedule_expired_while_the_app_was_closed_never_buys(tmp_path):
    loop, rules, activity, broker = _setup(
        tmp_path,
        FakeMarket(),
        rule=_schedule_rule(now=NOW - timedelta(minutes=6)),
    )

    loop.tick()

    assert broker.requests == []
    saved = rules.load()[0]
    assert saved["status"] == "expired"
    assert saved["schedule"]["buys_done"] == 0
    assert saved["schedule"]["skipped"] == 5
    messages = [item for item in activity.read() if item["kind"] == "rules"]
    skipped = [item for item in messages if item["message"] == "schedule skipped"]
    assert skipped[-1]["data"]["count"] == 5
    assert "schedule expired" in [item["message"] for item in messages]


def test_schedule_waits_when_the_market_is_closed(tmp_path):
    closed = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)
    loop, rules, activity, broker = _setup(
        tmp_path,
        FakeMarket(),
        rule=_schedule_rule(now=closed),
        clock=lambda: closed,
    )

    loop.tick()

    assert broker.requests == []
    assert rules.load()[0]["status"] == "active"
    assert "market closed" in [item["message"] for item in activity.read()]
