"""Milestone 4 one-shot execution. The API is fixed in docs/milestone-4-execution.md."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal, Protocol

from backend.core import ActivityLog, _read_json, _write_json
from backend.rules import Rule
from backend.rules_store import RuleStore

OrderState = Literal["new", "filled", "rejected", "canceled"]
ExecutionStatus = Literal["executed", "pending", "failed", "skipped"]


class BrokerUnavailable(RuntimeError):
    """A transient broker failure. The pending order is retried with its ID."""


@dataclass(frozen=True)
class OrderRequest:
    client_order_id: str
    rule_id: str
    symbol: str
    notional: Decimal
    quantity: Decimal | None = None


@dataclass(frozen=True)
class BrokerOrder:
    client_order_id: str
    order_id: str
    state: OrderState
    filled_qty: Decimal = Decimal("0")
    filled_avg_price: Decimal | None = None
    reason: str | None = None


@dataclass(frozen=True)
class ExecutionResult:
    status: ExecutionStatus
    client_order_id: str | None = None
    reason: str | None = None


class Broker(Protocol):
    def submit_buy(self, request: OrderRequest) -> BrokerOrder: ...

    def get_order(self, client_order_id: str) -> BrokerOrder | None: ...


class PendingOrders(Protocol):
    def add(self, request: OrderRequest, created_at: datetime) -> None: ...

    def all(self) -> list[OrderRequest]: ...

    def remove(self, client_order_id: str) -> None: ...


def new_client_order_id() -> str:
    """Return the one ID reused by every retry of this order."""
    return "tdprt-" + uuid.uuid4().hex


class PendingOrderStore:
    """Write-ahead store of orders sent to the broker."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def _records(self) -> list[dict[str, object]]:
        data = _read_json(self.path)
        return [item for item in data.get("orders", []) if isinstance(item, dict)]

    def _save(self, records: list[dict[str, object]]) -> None:
        _write_json(self.path, {"orders": records})

    def add(self, request: OrderRequest, created_at: datetime) -> None:
        records = [
            item for item in self._records() if item.get("rule_id") != request.rule_id
        ]
        records.append(
            {
                "client_order_id": request.client_order_id,
                "rule_id": request.rule_id,
                "symbol": request.symbol,
                "notional": str(request.notional),
                "quantity": (
                    str(request.quantity) if request.quantity is not None else None
                ),
                "created_at": created_at.isoformat(),
            }
        )
        self._save(records)

    def all(self) -> list[OrderRequest]:
        return [
            OrderRequest(
                client_order_id=str(item["client_order_id"]),
                rule_id=str(item["rule_id"]),
                symbol=str(item["symbol"]),
                notional=Decimal(str(item["notional"])),
                quantity=(
                    Decimal(str(item["quantity"]))
                    if item.get("quantity") is not None
                    else None
                ),
            )
            for item in self._records()
        ]

    def remove(self, client_order_id: str) -> None:
        records = [
            item
            for item in self._records()
            if item.get("client_order_id") != client_order_id
        ]
        self._save(records)


class Executor:
    def __init__(
        self,
        rules: RuleStore,
        pending: PendingOrders,
        broker: Broker,
        activity: ActivityLog,
        *,
        id_factory: Callable[[], str] = new_client_order_id,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self.rules = rules
        self.pending = pending
        self.broker = broker
        self.activity = activity
        self.id_factory = id_factory
        self.clock = clock

    def reconcile(self) -> list[ExecutionResult]:
        results = []
        for request in list(self.pending.all()):
            results.append(self._settle(request))
        return results

    def execute(
        self,
        rule: Rule,
        *,
        quote_age: float | None = None,
        estimated_notional: Decimal | None = None,
    ) -> ExecutionResult:
        for request in self.pending.all():
            if request.rule_id == rule.id:
                return self._settle(request, quote_age=quote_age, resubmit=True)

        notional = rule.action.notional_usd
        if notional is None:
            notional = estimated_notional
        if notional is None:
            raise ValueError("a share order needs a price estimate")
        request = OrderRequest(
            client_order_id=self.id_factory(),
            rule_id=rule.id,
            symbol=rule.symbol,
            notional=notional,
            quantity=rule.action.quantity_shares,
        )
        self.pending.add(request, datetime.now(UTC))
        return self._submit(request, quote_age)

    def _schedule_progress(self, rule_id: str) -> dict[str, int]:
        for item in self.rules.load():
            if item.get("id") != rule_id or item.get("type") != "schedule":
                continue
            schedule = item.get("schedule") or {}
            return {
                "buy_number": int(schedule.get("buys_done", 0)) + 1,
                "buy_count": int(schedule.get("buy_count", 0)),
            }
        return {}

    def _submit(
        self, request: OrderRequest, quote_age: float | None = None
    ) -> ExecutionResult:
        try:
            order = self.broker.submit_buy(request)
        except BrokerUnavailable:
            return ExecutionResult(
                status="pending", client_order_id=request.client_order_id
            )
        self.activity.append(
            "orders",
            "order sent",
            {
                "rule_id": request.rule_id,
                "symbol": request.symbol,
                "side": "buy",
                "notional": str(request.notional),
                "quantity": (
                    str(request.quantity) if request.quantity is not None else None
                ),
                "client_order_id": request.client_order_id,
                "age_seconds": quote_age,
                **self._schedule_progress(request.rule_id),
            },
        )
        return self._finish(request, order)

    def _settle(
        self,
        request: OrderRequest,
        *,
        quote_age: float | None = None,
        resubmit: bool = False,
    ) -> ExecutionResult:
        try:
            order = self.broker.get_order(request.client_order_id)
        except BrokerUnavailable:
            return ExecutionResult(
                status="pending", client_order_id=request.client_order_id
            )
        if order is None:
            if resubmit:
                return self._submit(request, quote_age)
            return ExecutionResult(
                status="pending", client_order_id=request.client_order_id
            )
        return self._finish(request, order)

    def reject(self, rule: Rule, reason: str) -> ExecutionResult:
        self._mark_rule(rule.id, "failed", None)
        self.activity.append(
            "orders",
            "order rejected",
            {"rule_id": rule.id, "symbol": rule.symbol, "reason": reason},
        )
        return ExecutionResult(status="failed", reason=reason)

    def _finish(self, request: OrderRequest, order: BrokerOrder) -> ExecutionResult:
        progress = self._schedule_progress(request.rule_id)
        if order.state == "filled":
            self._complete_rule(request.rule_id, order.order_id)
            self.activity.append(
                "orders",
                "order filled",
                {
                    "rule_id": request.rule_id,
                    "symbol": request.symbol,
                    "client_order_id": request.client_order_id,
                    "order_id": order.order_id,
                    "filled_qty": str(order.filled_qty),
                    "filled_avg_price": (
                        str(order.filled_avg_price)
                        if order.filled_avg_price is not None
                        else None
                    ),
                    **progress,
                },
            )
            self.pending.remove(request.client_order_id)
            return ExecutionResult(
                status="executed", client_order_id=request.client_order_id
            )

        if order.state in {"rejected", "canceled"}:
            reason = order.reason or order.state
            self._mark_rule(request.rule_id, "failed", None)
            self.activity.append(
                "orders",
                "order rejected",
                {
                    "rule_id": request.rule_id,
                    "symbol": request.symbol,
                    "client_order_id": request.client_order_id,
                    "order_id": order.order_id,
                    "reason": reason,
                    **progress,
                },
            )
            self.pending.remove(request.client_order_id)
            return ExecutionResult(
                status="failed",
                client_order_id=request.client_order_id,
                reason=reason,
            )

        return ExecutionResult(status="pending", client_order_id=request.client_order_id)

    def _mark_rule(self, rule_id: str, status: str, order_id: str | None) -> None:
        rules = self.rules.load()
        for item in rules:
            if item.get("id") == rule_id:
                item["status"] = status
                item["executed_at"] = (
                    self.clock().isoformat() if status == "executed" else None
                )
                item["order_id"] = order_id
        self.rules.save(rules)

    def _complete_rule(self, rule_id: str, order_id: str) -> None:
        rules = self.rules.load()
        for item in rules:
            if item.get("id") != rule_id:
                continue
            if item.get("type") != "schedule":
                item["status"] = "executed"
                item["executed_at"] = self.clock().isoformat()
                item["order_id"] = order_id
                self.rules.save(rules)
                return
            if item.get("order_id") == order_id:
                return
            schedule = dict(item.get("schedule") or {})
            done = int(schedule.get("buys_done", 0)) + 1
            total = int(schedule.get("buy_count", done))
            now = self.clock()
            schedule["buys_done"] = done
            item["order_id"] = order_id
            if done >= total:
                item["status"] = "executed"
                item["executed_at"] = now.isoformat()
                schedule["next_at"] = None
            else:
                item["status"] = "active"
                item["executed_at"] = None
                interval = int(schedule.get("interval_minutes", 1))
                schedule["next_at"] = (
                    now + timedelta(minutes=interval)
                ).isoformat()
            item["schedule"] = schedule
            self.rules.save(rules)
            return
