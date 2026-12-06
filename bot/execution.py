"""Milestone 4 one-shot execution. The API is fixed in docs/milestone-4-execution.md."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal, Protocol

from backend.core import ActivityLog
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
    raise NotImplementedError


class PendingOrderStore:
    """Write-ahead store of orders sent to the broker."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def add(self, request: OrderRequest, created_at: datetime) -> None:
        raise NotImplementedError

    def all(self) -> list[OrderRequest]:
        raise NotImplementedError

    def remove(self, client_order_id: str) -> None:
        raise NotImplementedError


class Executor:
    def __init__(
        self,
        rules: RuleStore,
        pending: PendingOrders,
        broker: Broker,
        activity: ActivityLog,
        *,
        id_factory: Callable[[], str] = new_client_order_id,
    ):
        self.rules = rules
        self.pending = pending
        self.broker = broker
        self.activity = activity
        self.id_factory = id_factory

    def reconcile(self) -> list[ExecutionResult]:
        raise NotImplementedError

    def execute(self, rule: Rule) -> ExecutionResult:
        raise NotImplementedError
