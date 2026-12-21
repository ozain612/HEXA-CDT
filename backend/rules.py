from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
MAX_SCHEDULE_MINUTES = 390


def _decimal(value: Any, field_name: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError(f"{field_name} must be a number") from error
    if not number.is_finite():
        raise ValueError(f"{field_name} must be finite")
    return number


def _reject_unknown(data: dict[str, Any], allowed: set[str], name: str) -> None:
    extra = sorted(set(data) - allowed)
    if extra:
        raise ValueError(f"unknown {name} field: {extra[0]}")


@dataclass(frozen=True)
class Bar:
    symbol: str
    start: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal = Decimal("0")

    def __post_init__(self):
        if self.start.tzinfo is None:
            raise ValueError("bar start must be timezone-aware")
        object.__setattr__(self, "symbol", self.symbol.strip().upper())
        for name in ("open", "high", "low", "close", "volume"):
            object.__setattr__(self, name, _decimal(getattr(self, name), name))

    @property
    def end(self) -> datetime:
        return self.start + timedelta(minutes=1)


def session_key(moment: datetime, asset_class: str) -> str | None:
    if moment.tzinfo is None:
        raise ValueError("moment must be timezone-aware")
    if asset_class == "crypto":
        return "crypto"
    local = moment.astimezone(ET)
    if local.weekday() >= 5:
        return None
    if local.time() < time(9, 30) or local.time() >= time(16, 0):
        return None
    return local.date().isoformat()


@dataclass(frozen=True)
class WindowAverage:
    value: Decimal | None
    bars_used: int
    reason: str | None


def window_average(
    bars: list[Bar],
    now: datetime,
    minutes: int,
    asset_class: str,
    symbol: str,
    *,
    window_end_minutes_ago: int = 0,
) -> WindowAverage:
    if minutes <= 0:
        raise ValueError("window minutes must be positive")
    if not 0 <= window_end_minutes_ago < minutes:
        raise ValueError("window end must be before the window start")
    session = session_key(now, asset_class)
    if session is None:
        return WindowAverage(None, 0, "market closed")

    start = now - timedelta(minutes=minutes)
    end = now - timedelta(minutes=window_end_minutes_ago)
    seen: set[datetime] = set()
    chosen: list[Bar] = []
    for item in bars:
        if item.symbol != symbol.strip().upper():
            continue
        if item.end > end or item.end <= start:
            continue
        if session_key(item.start, asset_class) != session:
            continue
        if item.start in seen:
            continue
        seen.add(item.start)
        chosen.append(item)

    expected = minutes - window_end_minutes_ago
    needed = (expected + 1) // 2
    if len(chosen) < needed:
        return WindowAverage(None, len(chosen), "not enough data")

    total = sum((item.close for item in chosen), Decimal("0"))
    return WindowAverage(total / Decimal(len(chosen)), len(chosen), None)


def last_close(
    bars: list[Bar], now: datetime, asset_class: str, symbol: str
) -> Decimal | None:
    session = session_key(now, asset_class)
    if session is None:
        return None
    close: Decimal | None = None
    latest: datetime | None = None
    for item in bars:
        if item.symbol != symbol.strip().upper():
            continue
        if item.end > now:
            continue
        if asset_class != "crypto" and session_key(item.start, asset_class) != session:
            continue
        if latest is None or item.start > latest:
            latest = item.start
            close = item.close
    return close


@dataclass(frozen=True)
class Condition:
    window_start_minutes_ago: int
    min_increase_pct: Decimal
    window_end_minutes_ago: int = 0
    direction: str = "above"

    @property
    def window_minutes(self) -> int:
        return self.window_start_minutes_ago


@dataclass(frozen=True)
class Action:
    side: str
    notional_usd: Decimal | None = None
    quantity_shares: Decimal | None = None

    def notional_at(self, price: Decimal) -> Decimal:
        if self.notional_usd is not None:
            return self.notional_usd
        if self.quantity_shares is None:
            raise ValueError("action has no amount")
        return self.quantity_shares * _decimal(price, "price")


@dataclass(frozen=True)
class Exit:
    type: str
    minutes: int


@dataclass(frozen=True)
class Schedule:
    interval_minutes: int
    buy_count: int
    buys_done: int = 0
    skipped: int = 0
    next_at: str | None = None
    expires_at: str | None = None


def _iso_or_none(value: Any, name: str) -> str | None:
    if value is None:
        return None
    text = str(value)
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{name} must be an ISO timestamp") from error
    if moment.tzinfo is None:
        raise ValueError(f"{name} must include a timezone")
    return text


@dataclass(frozen=True)
class Rule:
    id: str
    symbol: str
    asset_class: str
    mode: str
    condition: Condition | None
    action: Action
    type: str = "trigger"
    schedule: Schedule | None = None
    text: str = ""
    max_open_positions: int | None = None
    exit: Exit | None = None
    parsed_by: str | None = None
    status: str = "active"
    created_at: str | None = None
    executed_at: str | None = None
    order_id: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Rule:
        if not isinstance(data, dict):
            raise ValueError("rule must be a JSON object")
        _reject_unknown(
            data,
            {
                "id",
                "type",
                "text",
                "symbol",
                "asset_class",
                "mode",
                "condition",
                "action",
                "schedule",
                "max_open_positions",
                "exit",
                "parsed_by",
                "status",
                "created_at",
                "executed_at",
                "order_id",
            },
            "rule",
        )
        rule_type = str(data.get("type", "trigger"))
        if rule_type not in {"trigger", "schedule"}:
            raise ValueError("type must be trigger or schedule")
        mode = data.get("mode", "once")
        if mode not in {"once", "continuous"}:
            raise ValueError("mode must be once or continuous")
        if rule_type == "schedule" and mode != "once":
            raise ValueError("schedule rules run once")
        asset_class = data.get("asset_class", "stock")
        if asset_class not in {"stock", "crypto"}:
            raise ValueError("asset_class must be stock or crypto")
        symbol = str(data.get("symbol", "")).strip().upper()
        if not symbol:
            raise ValueError("symbol is required")

        condition = None
        schedule = None
        if rule_type == "trigger":
            condition_data = data.get("condition")
            if not isinstance(condition_data, dict):
                raise ValueError("condition is required")
            _reject_unknown(
                condition_data,
                {
                    "compare",
                    "against",
                    "window_minutes",
                    "window_start_minutes_ago",
                    "window_end_minutes_ago",
                    "min_increase_pct",
                    "direction",
                },
                "condition",
            )
            if condition_data.get("compare", "current_price") != "current_price":
                raise ValueError("condition compare must be current_price")
            if condition_data.get("against") != "avg_price_window":
                raise ValueError("condition against must be avg_price_window")
            has_offsets = (
                "window_start_minutes_ago" in condition_data
                or "window_end_minutes_ago" in condition_data
            )
            if has_offsets and "window_minutes" in condition_data:
                raise ValueError(
                    "use window_minutes or window_start/end minutes, not both"
                )
            if has_offsets:
                try:
                    window_start = int(
                        condition_data.get("window_start_minutes_ago", 0)
                    )
                    window_end = int(condition_data.get("window_end_minutes_ago", 0))
                except (TypeError, ValueError) as error:
                    raise ValueError("window minutes must be integers") from error
                if window_start <= 0:
                    raise ValueError("window_start_minutes_ago must be positive")
                if window_end < 0:
                    raise ValueError("window_end_minutes_ago must not be negative")
                if window_end >= window_start:
                    raise ValueError(
                        "window_end_minutes_ago must be less than "
                        "window_start_minutes_ago"
                    )
            else:
                try:
                    window_start = int(condition_data.get("window_minutes", 0))
                except (TypeError, ValueError) as error:
                    raise ValueError("window_minutes must be an integer") from error
                if window_start <= 0:
                    raise ValueError("window_minutes must be positive")
                window_end = 0
            if "min_increase_pct" not in condition_data:
                raise ValueError("min_increase_pct is required")
            min_increase_pct = _decimal(
                condition_data["min_increase_pct"], "min_increase_pct"
            )
            if min_increase_pct < 0:
                raise ValueError("min_increase_pct must not be negative")
            direction = str(condition_data.get("direction", "above"))
            if direction not in {"above", "below"}:
                raise ValueError("direction must be above or below")
            condition = Condition(
                window_start, min_increase_pct, window_end, direction
            )
            if data.get("schedule") is not None:
                raise ValueError("trigger rules cannot have a schedule")
        else:
            if data.get("condition") is not None:
                raise ValueError("schedule rules cannot have a condition")
            if data.get("exit") is not None:
                raise ValueError("schedule rules cannot have an exit")
            if data.get("max_open_positions") is not None:
                raise ValueError("schedule rules cannot have a position limit")
            schedule_data = data.get("schedule")
            if not isinstance(schedule_data, dict):
                raise ValueError("schedule is required")
            _reject_unknown(
                schedule_data,
                {
                    "interval_minutes",
                    "buy_count",
                    "buys_done",
                    "skipped",
                    "next_at",
                    "expires_at",
                },
                "schedule",
            )
            try:
                interval_minutes = int(schedule_data.get("interval_minutes", 0))
                buy_count = int(schedule_data.get("buy_count", 0))
                buys_done = int(schedule_data.get("buys_done", 0))
                skipped = int(schedule_data.get("skipped", 0))
            except (TypeError, ValueError) as error:
                raise ValueError("schedule counts must be integers") from error
            if interval_minutes <= 0:
                raise ValueError("interval_minutes must be positive")
            if buy_count <= 0:
                raise ValueError("buy_count must be positive")
            if interval_minutes * buy_count > MAX_SCHEDULE_MINUTES:
                raise ValueError(
                    "schedule duration must be at most one trading day"
                )
            if not 0 <= buys_done <= buy_count:
                raise ValueError("buys_done must be between 0 and buy_count")
            if not 0 <= skipped <= buy_count:
                raise ValueError("skipped must be between 0 and buy_count")
            schedule = Schedule(
                interval_minutes=interval_minutes,
                buy_count=buy_count,
                buys_done=buys_done,
                skipped=skipped,
                next_at=_iso_or_none(schedule_data.get("next_at"), "next_at"),
                expires_at=_iso_or_none(schedule_data.get("expires_at"), "expires_at"),
            )

        action_data = data.get("action")
        if not isinstance(action_data, dict):
            raise ValueError("action is required")
        _reject_unknown(
            action_data, {"side", "notional_usd", "quantity_shares"}, "action"
        )
        side = action_data.get("side")
        if side != "buy":
            raise ValueError("only buy actions are supported")
        has_notional = action_data.get("notional_usd") is not None
        has_quantity = action_data.get("quantity_shares") is not None
        if not has_notional and not has_quantity:
            raise ValueError("notional_usd or quantity_shares is required")
        if has_notional and has_quantity:
            raise ValueError("use only one of notional_usd or quantity_shares")
        notional_usd = None
        quantity_shares = None
        if has_notional:
            notional_usd = _decimal(action_data["notional_usd"], "notional_usd")
            if notional_usd <= 0:
                raise ValueError("notional_usd must be positive")
        else:
            quantity_shares = _decimal(
                action_data["quantity_shares"], "quantity_shares"
            )
            if quantity_shares <= 0:
                raise ValueError("quantity_shares must be positive")

        max_open_positions = data.get("max_open_positions")
        if max_open_positions is not None:
            try:
                max_open_positions = int(max_open_positions)
            except (TypeError, ValueError) as error:
                raise ValueError("max_open_positions must be an integer") from error
            if max_open_positions < 1:
                raise ValueError("max_open_positions must be at least 1")

        exit_data = data.get("exit")
        exit_rule = None
        if exit_data is not None:
            if not isinstance(exit_data, dict):
                raise ValueError("exit must be an object")
            _reject_unknown(exit_data, {"type", "minutes"}, "exit")
            if exit_data.get("type") != "hold_minutes":
                raise ValueError("only hold_minutes exits are supported")
            try:
                minutes = int(exit_data.get("minutes", 0))
            except (TypeError, ValueError) as error:
                raise ValueError("exit minutes must be an integer") from error
            if minutes <= 0:
                raise ValueError("exit minutes must be positive")
            exit_rule = Exit("hold_minutes", minutes)

        status = str(data.get("status", "active"))
        if status not in {"active", "executed", "failed", "stopped", "expired"}:
            raise ValueError("unknown rule status")

        return cls(
            id=str(data.get("id", "r_0001")),
            symbol=symbol,
            asset_class=asset_class,
            mode=mode,
            condition=condition,
            action=Action("buy", notional_usd, quantity_shares),
            type=rule_type,
            schedule=schedule,
            text=str(data.get("text", "")),
            max_open_positions=max_open_positions,
            exit=exit_rule,
            parsed_by=data.get("parsed_by"),
            status=status,
            created_at=data.get("created_at"),
            executed_at=data.get("executed_at"),
            order_id=data.get("order_id"),
        )

    def to_json(self) -> dict[str, Any]:
        action: dict[str, Any] = {"side": self.action.side}
        if self.action.notional_usd is not None:
            action["notional_usd"] = str(self.action.notional_usd)
        if self.action.quantity_shares is not None:
            action["quantity_shares"] = str(self.action.quantity_shares)
        data: dict[str, Any] = {
            "id": self.id,
            "type": self.type,
            "text": self.text,
            "symbol": self.symbol,
            "asset_class": self.asset_class,
            "mode": self.mode,
            "action": action,
            "parsed_by": self.parsed_by,
            "status": self.status,
            "created_at": self.created_at,
            "executed_at": self.executed_at,
            "order_id": self.order_id,
        }
        if self.condition is not None:
            condition = {
                "compare": "current_price",
                "against": "avg_price_window",
                "min_increase_pct": str(self.condition.min_increase_pct),
            }
            if self.condition.direction == "below":
                condition["direction"] = "below"
            if self.condition.window_end_minutes_ago:
                condition["window_start_minutes_ago"] = (
                    self.condition.window_start_minutes_ago
                )
                condition["window_end_minutes_ago"] = (
                    self.condition.window_end_minutes_ago
                )
            else:
                condition["window_minutes"] = self.condition.window_minutes
            data["condition"] = condition
        if self.schedule is not None:
            data["schedule"] = {
                "interval_minutes": self.schedule.interval_minutes,
                "buy_count": self.schedule.buy_count,
                "buys_done": self.schedule.buys_done,
                "skipped": self.schedule.skipped,
                "next_at": self.schedule.next_at,
                "expires_at": self.schedule.expires_at,
            }
        if self.max_open_positions is not None:
            data["max_open_positions"] = self.max_open_positions
        if self.exit is not None:
            data["exit"] = {"type": self.exit.type, "minutes": self.exit.minutes}
        return data


@dataclass(frozen=True)
class Decision:
    signal: bool
    reason: str | None
    price: Decimal | None
    average: Decimal | None
    bars_used: int
    expected_bars: int


def evaluate_rule(
    rule: Rule,
    bars: list[Bar],
    now: datetime,
    current_price: Decimal | None = None,
) -> Decision:
    if rule.type != "trigger" or rule.condition is None:
        raise ValueError("only trigger rules are evaluated")
    if rule.action.side != "buy":
        raise ValueError("only buy rules are evaluated")
    expected = (
        rule.condition.window_start_minutes_ago
        - rule.condition.window_end_minutes_ago
    )
    if session_key(now, rule.asset_class) is None:
        return Decision(False, "market closed", current_price, None, 0, expected)

    average = window_average(
        bars,
        now,
        rule.condition.window_start_minutes_ago,
        rule.asset_class,
        rule.symbol,
        window_end_minutes_ago=rule.condition.window_end_minutes_ago,
    )
    if average.value is None:
        return Decision(
            False,
            average.reason,
            current_price,
            None,
            average.bars_used,
            expected,
        )

    price = (
        _decimal(current_price, "current_price")
        if current_price is not None
        else last_close(bars, now, rule.asset_class, rule.symbol)
    )
    if price is None:
        return Decision(
            False, "no price", None, average.value, average.bars_used, expected
        )

    change = rule.condition.min_increase_pct / Decimal("100")
    if rule.condition.direction == "below":
        threshold = average.value * (Decimal("1") - change)
        signal = price <= threshold
    else:
        threshold = average.value * (Decimal("1") + change)
        signal = price >= threshold
    return Decision(
        signal,
        None if signal else "condition not met",
        price,
        average.value,
        average.bars_used,
        expected,
    )


@dataclass(frozen=True)
class Order:
    client_order_id: str
    rule_id: str
    symbol: str
    side: str
    notional: Decimal
    price: Decimal
    quantity: Decimal
    time: datetime


@dataclass
class Position:
    quantity: Decimal = Decimal("0")
    cost: Decimal = Decimal("0")


class FakeBroker:
    def __init__(self, cash: Decimal = Decimal("10000")):
        self.cash = _decimal(cash, "cash")
        if self.cash < 0:
            raise ValueError("cash must not be negative")
        self.positions: dict[str, Position] = {}
        self.orders: list[Order] = []
        self._sequence = 0

    def submit_buy(self, rule: Rule, price: Decimal, time: datetime) -> Order:
        fill_price = _decimal(price, "price")
        if fill_price <= 0:
            raise ValueError("price must be positive")
        if rule.action.quantity_shares is not None:
            quantity = rule.action.quantity_shares
            notional = quantity * fill_price
        else:
            notional = rule.action.notional_usd
            if notional is None:
                raise ValueError("action has no amount")
            quantity = notional / fill_price
        if notional > self.cash:
            raise ValueError("insufficient cash")

        self._sequence += 1
        self.cash -= notional
        position = self.positions.setdefault(rule.symbol, Position())
        position.quantity += quantity
        position.cost += notional
        order = Order(
            client_order_id=f"fake-{self._sequence:04d}",
            rule_id=rule.id,
            symbol=rule.symbol,
            side="buy",
            notional=notional,
            price=fill_price,
            quantity=quantity,
            time=time,
        )
        self.orders.append(order)
        return order


@dataclass(frozen=True)
class ReplayResult:
    decisions: list[tuple[datetime, Decision]]
    orders: list[Order]


def replay(
    rule: Rule, bars: list[Bar], broker: FakeBroker | None = None
) -> ReplayResult:
    if rule.type != "trigger":
        raise ValueError("replay supports trigger rules only")
    if rule.mode != "once":
        raise ValueError("replay supports once mode only")
    broker = broker if broker is not None else FakeBroker()
    series = sorted(
        (item for item in bars if item.symbol == rule.symbol), key=lambda item: item.start
    )
    decisions: list[tuple[datetime, Decision]] = []

    for index, current in enumerate(series):
        now = current.end
        if session_key(now, rule.asset_class) is None:
            continue
        decision = evaluate_rule(rule, series, now, current.close)
        decisions.append((now, decision))
        if not decision.signal:
            continue
        if broker.orders:
            break
        if index + 1 >= len(series):
            break
        fill = series[index + 1]
        if session_key(fill.start, rule.asset_class) != session_key(
            current.start, rule.asset_class
        ):
            break
        broker.submit_buy(rule, fill.open, fill.start)
        break

    return ReplayResult(decisions, list(broker.orders))
