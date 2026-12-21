"""The bot loop: evaluate once rules, respect the stale-data gate, place orders."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol

from backend.core import SafetyLimits, evaluate_order
from backend.rules import Bar, Rule, evaluate_rule, session_key
from backend.rules_store import RuleStore
from bot.execution import ExecutionResult, Executor

STALE_SECONDS = 90
DEFAULT_POLL_SECONDS = 5.0
MAX_BACKOFF_SECONDS = 60.0


class Market(Protocol):
    def quote(self, symbol: str) -> dict[str, Any]: ...

    def bars(self, symbol: str, minutes: int) -> list[Bar]: ...


def bars_from_rows(symbol: str, rows: list[dict[str, Any]]) -> list[Bar]:
    bars: list[Bar] = []
    for row in rows:
        try:
            start = datetime.fromisoformat(str(row["start"]).replace("Z", "+00:00"))
            if start.tzinfo is None:
                start = start.replace(tzinfo=UTC)
            bars.append(
                Bar(
                    symbol=symbol,
                    start=start,
                    open=row["open"],
                    high=row["high"],
                    low=row["low"],
                    close=row["close"],
                    volume=row.get("volume", 0),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return bars


def _moment(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment


@dataclass
class TickResult:
    evaluated: int = 0
    executed: list[ExecutionResult] = field(default_factory=list)
    waiting: bool = False


def account_blocks(side: str, account_ready: bool) -> bool:
    return side.lower() == "buy" and not account_ready


class BotLoop:
    def __init__(
        self,
        rules: RuleStore,
        executor: Executor,
        market: Market,
        activity: Any,
        *,
        state: Callable[[], str] = lambda: "paused",
        limits: Callable[[], SafetyLimits] = SafetyLimits,
        account: Callable[[], bool] = lambda: False,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        poll_seconds: float = DEFAULT_POLL_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.rules = rules
        self.executor = executor
        self.market = market
        self.activity = activity
        self.state = state
        self.limits = limits
        self.account = account
        self.clock = clock
        self.poll_seconds = poll_seconds
        self.sleep = sleep
        self._waiting: set[str] = set()
        self._account_waiting: set[str] = set()

    def reconcile(self) -> list[ExecutionResult]:
        return self.executor.reconcile()

    def tick(self) -> TickResult:
        result = TickResult()
        if self.state() != "running":
            return result

        now = self.clock()
        limits = self.limits()
        for item in self.rules.load():
            rule = Rule.from_json(item)
            if rule.status != "active":
                continue
            if rule.type == "schedule":
                result.evaluated += 1
                if rule.schedule is None:
                    continue
                schedule = rule.schedule
                next_at = _moment(schedule.next_at)
                expires_at = _moment(schedule.expires_at)
                if expires_at is None:
                    data = rule.to_json()
                    data["schedule"]["next_at"] = now.isoformat()
                    data["schedule"]["expires_at"] = (
                        now
                        + timedelta(
                            minutes=schedule.buy_count * schedule.interval_minutes
                        )
                    ).isoformat()
                    self.rules.update(rule.id, data)
                    rule = Rule.from_json(data)
                    schedule = rule.schedule
                    next_at = _moment(schedule.next_at)
                    expires_at = _moment(schedule.expires_at)
                if expires_at is not None and now >= expires_at:
                    self._expire(rule)
                    continue
                if next_at is not None and expires_at is not None:
                    interval = timedelta(minutes=schedule.interval_minutes)
                    if now >= next_at + interval:
                        missed = int((now - next_at) / interval)
                        data = rule.to_json()
                        data["schedule"]["skipped"] = schedule.skipped + missed
                        data["schedule"]["next_at"] = (
                            next_at + interval * missed
                        ).isoformat()
                        self.rules.update(rule.id, data)
                        self.activity.append(
                            "rules",
                            "schedule skipped",
                            {
                                "rule_id": rule.id,
                                "symbol": rule.symbol,
                                "count": missed,
                                "skipped": data["schedule"]["skipped"],
                                "buy_count": schedule.buy_count,
                            },
                        )
                        rule = Rule.from_json(data)
                        schedule = rule.schedule
                        next_at = _moment(schedule.next_at)
                if next_at is not None and now < next_at:
                    continue
                if session_key(now, rule.asset_class) is None:
                    result.waiting = True
                    if rule.id not in self._waiting:
                        self._waiting.add(rule.id)
                        self.activity.append(
                            "waiting",
                            "market closed",
                            {"rule_id": rule.id, "symbol": rule.symbol},
                        )
                    continue
                self._waiting.discard(rule.id)
            else:
                # shortcut: continuous rules arrive with scan/position limits in milestone 6.
                if rule.mode != "once":
                    continue
                result.evaluated += 1

            quote = self.market.quote(rule.symbol)
            price = quote.get("price")
            age = quote.get("age_seconds")
            if (
                price is None
                or quote.get("stale", True)
                or (age is not None and age > STALE_SECONDS)
            ):
                result.waiting = True
                if rule.id not in self._waiting:
                    self._waiting.add(rule.id)
                    self.activity.append(
                        "waiting",
                        "waiting for data",
                        {
                            "rule_id": rule.id,
                            "symbol": rule.symbol,
                            "age_seconds": age,
                        },
                    )
                continue
            self._waiting.discard(rule.id)

            if rule.type == "trigger" and rule.condition is not None:
                bars = self.market.bars(
                    rule.symbol, rule.condition.window_start_minutes_ago
                )
                decision = evaluate_rule(rule, bars, now, Decimal(str(price)))
                if not decision.signal:
                    self._account_waiting.discard(rule.id)
                    continue

            if account_blocks(rule.action.side, self.account()):
                result.waiting = True
                if rule.id not in self._account_waiting:
                    self._account_waiting.add(rule.id)
                    self.activity.append(
                        "waiting",
                        "account data unavailable",
                        {"rule_id": rule.id, "symbol": rule.symbol},
                    )
                continue
            self._account_waiting.discard(rule.id)

            notional = rule.action.notional_at(Decimal(str(price)))
            allowed, reason = evaluate_order("buy", notional, limits)
            if not allowed:
                self.executor.reject(rule, reason or "blocked by the safety limits")
                continue

            result.executed.append(
                self.executor.execute(
                    rule, quote_age=age, estimated_notional=notional
                )
            )
        return result

    def _expire(self, rule: Rule) -> None:
        schedule = rule.schedule
        if schedule is None:
            return
        remaining = max(
            0, schedule.buy_count - schedule.buys_done - schedule.skipped
        )
        if remaining:
            data = rule.to_json()
            data["schedule"]["skipped"] = schedule.skipped + remaining
            self.rules.update(rule.id, data)
            self.activity.append(
                "rules",
                "schedule skipped",
                {
                    "rule_id": rule.id,
                    "symbol": rule.symbol,
                    "count": remaining,
                    "skipped": data["schedule"]["skipped"],
                    "buy_count": schedule.buy_count,
                },
            )
        data = rule.to_json()
        data["status"] = "expired"
        data["executed_at"] = None
        data["schedule"]["next_at"] = None
        data["schedule"]["skipped"] = schedule.skipped + remaining
        self.rules.update(rule.id, data)
        self.activity.append(
            "rules",
            "schedule expired",
            {
                "rule_id": rule.id,
                "symbol": rule.symbol,
                "skipped": data["schedule"]["skipped"],
            },
        )
        self._waiting.discard(rule.id)
        self._account_waiting.discard(rule.id)

    def run(self, stop: threading.Event) -> None:
        self.reconcile()
        backoff = self.poll_seconds
        while not stop.is_set():
            tick = self.tick()
            if tick.waiting:
                backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)
            else:
                backoff = self.poll_seconds
            stop.wait(backoff)
