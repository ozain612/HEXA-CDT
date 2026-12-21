import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from backend.core import ActivityLog
from backend.rules import Rule
from backend.rules_store import RuleStore
from bot.execution import (
    BrokerOrder,
    BrokerUnavailable,
    ExecutionResult,
    Executor,
    OrderRequest,
    PendingOrderStore,
    new_client_order_id,
)


def _rule() -> Rule:
    return Rule.from_json(
        {
            "id": "r_0001",
            "type": "trigger",
            "symbol": "NVDA",
            "condition": {
                "against": "avg_price_window",
                "window_minutes": 5,
                "min_increase_pct": 1,
            },
            "action": {"side": "buy", "notional_usd": 100},
        }
    )


def _schedule_rule(now: datetime, count: int = 2) -> Rule:
    return Rule.from_json(
        {
            "id": "r_0002",
            "type": "schedule",
            "symbol": "NVDA",
            "asset_class": "stock",
            "mode": "once",
            "schedule": {
                "interval_minutes": 1,
                "buy_count": count,
                "buys_done": 0,
                "next_at": now.isoformat(),
                "expires_at": (now + timedelta(minutes=count)).isoformat(),
            },
            "action": {"side": "buy", "notional_usd": 1},
        }
    )


def _rules(tmp_path, rule: Rule) -> RuleStore:
    store = RuleStore(tmp_path / "rules.json")
    store.save([rule.to_json()])
    return store


class FakeBroker:
    def __init__(self, state: str = "filled", fail_times: int = 0):
        self.state = state
        self.fail_times = fail_times
        self.requests: list[OrderRequest] = []
        self.known: dict[str, BrokerOrder] = {}
        self.pending = None
        self.pending_at_submit: list[OrderRequest] | None = None

    def submit_buy(self, request: OrderRequest) -> BrokerOrder:
        self.requests.append(request)
        if self.pending is not None:
            self.pending_at_submit = self.pending.all()
        if self.fail_times:
            self.fail_times -= 1
            raise BrokerUnavailable("temporary network failure")
        filled = self.state == "filled"
        order = BrokerOrder(
            client_order_id=request.client_order_id,
            order_id=f"b-{len(self.requests)}",
            state=self.state,
            filled_qty=Decimal("1") if filled else Decimal("0"),
            filled_avg_price=Decimal("150") if filled else None,
            reason=None if filled else "no buying power",
        )
        self.known[request.client_order_id] = order
        return order

    def get_order(self, client_order_id: str) -> BrokerOrder | None:
        return self.known.get(client_order_id)


def test_client_order_ids_are_unique():
    ids = [new_client_order_id() for _ in range(50)]

    assert len(set(ids)) == 50
    assert all(re.fullmatch(r"tdprt-[0-9a-f]{32}", item) for item in ids)


def test_pending_order_is_on_disk_before_submit(tmp_path):
    rule = _rule()
    rules = _rules(tmp_path, rule)
    pending = PendingOrderStore(tmp_path / "pending_orders.json")
    activity = ActivityLog(tmp_path / "activity.jsonl")
    broker = FakeBroker()
    broker.pending = pending
    client_order_id = "tdprt-" + "a" * 32

    result = Executor(
        rules, pending, broker, activity, id_factory=lambda: client_order_id
    ).execute(rule)

    assert result.status == "executed"
    assert [item.client_order_id for item in broker.pending_at_submit or []] == [
        client_order_id
    ]
    assert pending.all() == []

    saved = rules.load()[0]
    assert saved["status"] == "executed"
    assert saved["executed_at"]
    assert saved["order_id"] == "b-1"

    logged = json.dumps(activity.read())
    assert client_order_id in logged
    assert "b-1" in logged


def test_share_order_keeps_its_quantity_and_price_estimate(tmp_path):
    rule = Rule.from_json(
        {
            "id": "r_0001",
            "type": "trigger",
            "symbol": "NVDA",
            "condition": {
                "against": "avg_price_window",
                "window_minutes": 5,
                "min_increase_pct": 1,
            },
            "action": {"side": "buy", "quantity_shares": 2},
        }
    )
    rules = _rules(tmp_path, rule)
    pending = PendingOrderStore(tmp_path / "pending_orders.json")
    activity = ActivityLog(tmp_path / "activity.jsonl")
    broker = FakeBroker()

    Executor(rules, pending, broker, activity).execute(
        rule, estimated_notional=Decimal("300")
    )

    assert len(broker.requests) == 1
    assert broker.requests[0].quantity == Decimal("2")
    assert broker.requests[0].notional == Decimal("300")
    assert pending.all() == []


def test_retry_reuses_same_client_order_id(tmp_path):
    rule = _rule()
    rules = _rules(tmp_path, rule)
    pending = PendingOrderStore(tmp_path / "pending_orders.json")
    activity = ActivityLog(tmp_path / "activity.jsonl")
    broker = FakeBroker(fail_times=1)
    client_order_id = "tdprt-" + "b" * 32
    executor = Executor(
        rules, pending, broker, activity, id_factory=lambda: client_order_id
    )

    first = executor.execute(rule)
    second = executor.execute(rule)

    assert first.status == "pending"
    assert second.status == "executed"
    assert [item.client_order_id for item in broker.requests] == [
        client_order_id,
        client_order_id,
    ]


def test_restart_reconciles_without_a_second_buy(tmp_path):
    rule = _rule()
    rules = _rules(tmp_path, rule)
    pending = PendingOrderStore(tmp_path / "pending_orders.json")
    activity = ActivityLog(tmp_path / "activity.jsonl")
    request = OrderRequest(
        client_order_id="tdprt-" + "c" * 32,
        rule_id=rule.id,
        symbol=rule.symbol,
        notional=rule.action.notional_usd,
    )
    pending.add(request, datetime.now(UTC))
    broker = FakeBroker()
    broker.known[request.client_order_id] = BrokerOrder(
        client_order_id=request.client_order_id,
        order_id="b-9",
        state="filled",
        filled_qty=Decimal("1"),
        filled_avg_price=Decimal("150"),
    )

    results = Executor(rules, pending, broker, activity).reconcile()

    assert results == [
        ExecutionResult(status="executed", client_order_id=request.client_order_id)
    ]
    assert broker.requests == []
    saved = rules.load()[0]
    assert saved["status"] == "executed"
    assert saved["order_id"] == "b-9"


def test_schedule_restart_reconciles_without_a_second_buy(tmp_path):
    now = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
    rule = _schedule_rule(now, count=2)
    rules = _rules(tmp_path, rule)
    pending = PendingOrderStore(tmp_path / "pending_orders.json")
    activity = ActivityLog(tmp_path / "activity.jsonl")
    request = OrderRequest(
        client_order_id="tdprt-" + "8" * 32,
        rule_id=rule.id,
        symbol=rule.symbol,
        notional=rule.action.notional_usd,
    )
    pending.add(request, now)
    broker = FakeBroker()
    broker.known[request.client_order_id] = BrokerOrder(
        client_order_id=request.client_order_id,
        order_id="b-8",
        state="filled",
        filled_qty=Decimal("1"),
        filled_avg_price=Decimal("150"),
    )

    results = Executor(rules, pending, broker, activity, clock=lambda: now).reconcile()

    assert results == [
        ExecutionResult(status="executed", client_order_id=request.client_order_id)
    ]
    assert broker.requests == []
    saved = rules.load()[0]
    assert saved["schedule"]["buys_done"] == 1
    assert saved["status"] == "active"
    assert saved["schedule"]["next_at"] == (now + timedelta(minutes=1)).isoformat()


def test_rejected_order_is_failed_not_red(tmp_path):
    rule = _rule()
    rules = _rules(tmp_path, rule)
    pending = PendingOrderStore(tmp_path / "pending_orders.json")
    activity = ActivityLog(tmp_path / "activity.jsonl")
    broker = FakeBroker(state="rejected")

    result = Executor(
        rules,
        pending,
        broker,
        activity,
        id_factory=lambda: "tdprt-" + "d" * 32,
    ).execute(rule)

    assert result.status == "failed"
    assert result.reason == "no buying power"
    saved = rules.load()[0]
    assert saved["status"] == "failed"
    assert saved["executed_at"] is None
    assert pending.all() == []
    assert "no buying power" in json.dumps(activity.read())

def test_transient_reconcile_failure_keeps_order_pending(tmp_path):
    rule = _rule()
    rules = _rules(tmp_path, rule)
    pending = PendingOrderStore(tmp_path / "pending_orders.json")
    activity = ActivityLog(tmp_path / "activity.jsonl")
    request = OrderRequest(
        client_order_id="tdprt-" + "e" * 32,
        rule_id=rule.id,
        symbol=rule.symbol,
        notional=rule.action.notional_usd,
    )
    pending.add(request, datetime.now(UTC))
    broker = FakeBroker()

    def unavailable(_client_order_id):
        raise BrokerUnavailable("broker down")

    broker.get_order = unavailable

    results = Executor(rules, pending, broker, activity).reconcile()

    assert results == [
        ExecutionResult(status="pending", client_order_id=request.client_order_id)
    ]
    assert broker.requests == []
    assert pending.all() == [request]


def test_reconcile_does_not_resubmit_an_order_the_broker_never_got(tmp_path):
    rule = _rule()
    rules = _rules(tmp_path, rule)
    pending = PendingOrderStore(tmp_path / "pending_orders.json")
    activity = ActivityLog(tmp_path / "activity.jsonl")
    request = OrderRequest(
        client_order_id="tdprt-" + "f" * 32,
        rule_id=rule.id,
        symbol=rule.symbol,
        notional=rule.action.notional_usd,
    )
    pending.add(request, datetime.now(UTC))
    broker = FakeBroker()

    results = Executor(rules, pending, broker, activity).reconcile()

    assert results == [
        ExecutionResult(status="pending", client_order_id=request.client_order_id)
    ]
    assert broker.requests == []
    assert pending.all() == [request]
    assert [item["message"] for item in activity.read()] == []


def test_execute_resubmits_a_pending_order_with_the_same_id(tmp_path):
    rule = _rule()
    rules = _rules(tmp_path, rule)
    pending = PendingOrderStore(tmp_path / "pending_orders.json")
    activity = ActivityLog(tmp_path / "activity.jsonl")
    request = OrderRequest(
        client_order_id="tdprt-" + "9" * 32,
        rule_id=rule.id,
        symbol=rule.symbol,
        notional=rule.action.notional_usd,
    )
    pending.add(request, datetime.now(UTC))
    broker = FakeBroker()

    result = Executor(rules, pending, broker, activity).execute(rule, quote_age=1.5)

    assert result.status == "executed"
    assert [item.client_order_id for item in broker.requests] == [
        request.client_order_id
    ]
    sent = [item for item in activity.read() if item["message"] == "order sent"]
    assert sent[0]["data"]["age_seconds"] == 1.5


def test_reject_marks_failed_without_submitting(tmp_path):
    rule = _rule()
    rules = _rules(tmp_path, rule)
    pending = PendingOrderStore(tmp_path / "pending_orders.json")
    activity = ActivityLog(tmp_path / "activity.jsonl")
    broker = FakeBroker()

    result = Executor(rules, pending, broker, activity).reject(
        rule, "above the maximum order size"
    )

    assert result == ExecutionResult(status="failed", reason="above the maximum order size")
    assert broker.requests == []
    assert pending.all() == []
    saved = rules.load()[0]
    assert saved["status"] == "failed"
    assert saved["executed_at"] is None
    assert "above the maximum order size" in json.dumps(activity.read())


def test_schedule_order_activity_records_buy_number(tmp_path):
    now = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
    rule = _schedule_rule(now, count=2)
    rules = _rules(tmp_path, rule)
    pending = PendingOrderStore(tmp_path / "pending_orders.json")
    activity = ActivityLog(tmp_path / "activity.jsonl")
    broker = FakeBroker()
    executor = Executor(rules, pending, broker, activity, clock=lambda: now)

    executor.execute(rule)
    executor.execute(Rule.from_json(rules.load()[0]))

    sent = [item for item in activity.read() if item["message"] == "order sent"]
    filled = [item for item in activity.read() if item["message"] == "order filled"]
    assert sent[0]["data"]["buy_number"] == 1
    assert sent[0]["data"]["buy_count"] == 2
    assert sent[1]["data"]["buy_number"] == 2
    assert sent[1]["data"]["buy_count"] == 2
    assert filled[0]["data"]["buy_number"] == 1
    assert filled[1]["data"]["buy_number"] == 2


def test_schedule_fill_advances_and_final_fill_completes(tmp_path):
    now = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
    rule = _schedule_rule(now, count=2)
    rules = _rules(tmp_path, rule)
    pending = PendingOrderStore(tmp_path / "pending_orders.json")
    activity = ActivityLog(tmp_path / "activity.jsonl")
    broker = FakeBroker()
    executor = Executor(rules, pending, broker, activity, clock=lambda: now)

    executor.execute(rule)

    saved = rules.load()[0]
    assert saved["status"] == "active"
    assert saved["schedule"]["buys_done"] == 1
    assert saved["schedule"]["next_at"] == (now + timedelta(minutes=1)).isoformat()
    assert saved["executed_at"] is None

    executor.execute(Rule.from_json(saved))

    saved = rules.load()[0]
    assert saved["status"] == "executed"
    assert saved["schedule"]["buys_done"] == 2
    assert saved["schedule"]["next_at"] is None
    assert saved["executed_at"] == now.isoformat()
    assert len(broker.requests) == 2
