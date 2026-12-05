from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def _decimal(value: Any, field_name: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError(f"{field_name} must be a number") from error
    if not number.is_finite():
        raise ValueError(f"{field_name} must be finite")
    return number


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
    bars: list[Bar], now: datetime, minutes: int, asset_class: str, symbol: str
) -> WindowAverage:
    if minutes <= 0:
        raise ValueError("window minutes must be positive")
    session = session_key(now, asset_class)
    if session is None:
        return WindowAverage(None, 0, "market closed")

    start = now - timedelta(minutes=minutes)
    seen: set[datetime] = set()
    chosen: list[Bar] = []
    for item in bars:
        if item.symbol != symbol.strip().upper():
            continue
        if item.end > now or item.end <= start:
            continue
        if session_key(item.start, asset_class) != session:
            continue
        if item.start in seen:
            continue
        seen.add(item.start)
        chosen.append(item)

    needed = (minutes + 1) // 2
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
    window_minutes: int
    min_increase_pct: Decimal


@dataclass(frozen=True)
class Action:
    side: str
    notional_usd: Decimal


@dataclass(frozen=True)
class Rule:
    id: str
    symbol: str
    asset_class: str
    mode: str
    condition: Condition
    action: Action

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Rule":
        if not isinstance(data, dict):
            raise ValueError("rule must be a JSON object")
        if data.get("type") != "trigger":
            raise ValueError("only trigger rules are supported")
        if data.get("mode", "once") != "once":
            raise ValueError("only once mode is supported")
        asset_class = data.get("asset_class", "stock")
        if asset_class not in {"stock", "crypto"}:
            raise ValueError("asset_class must be stock or crypto")
        symbol = str(data.get("symbol", "")).strip().upper()
        if not symbol:
            raise ValueError("symbol is required")

        condition_data = data.get("condition")
        if not isinstance(condition_data, dict):
            raise ValueError("condition is required")
        if condition_data.get("compare", "current_price") != "current_price":
            raise ValueError("condition compare must be current_price")
        if condition_data.get("against") != "avg_price_window":
            raise ValueError("condition against must be avg_price_window")
        try:
            window_minutes = int(condition_data.get("window_minutes", 0))
        except (TypeError, ValueError) as error:
            raise ValueError("window_minutes must be an integer") from error
        if window_minutes <= 0:
            raise ValueError("window_minutes must be positive")
        if "min_increase_pct" not in condition_data:
            raise ValueError("min_increase_pct is required")
        min_increase_pct = _decimal(
            condition_data["min_increase_pct"], "min_increase_pct"
        )
        if min_increase_pct < 0:
            raise ValueError("min_increase_pct must not be negative")

        action_data = data.get("action")
        if not isinstance(action_data, dict):
            raise ValueError("action is required")
        side = action_data.get("side")
        if side != "buy":
            raise ValueError("only buy actions are supported")
        notional_usd = _decimal(action_data.get("notional_usd", 0), "notional_usd")
        if notional_usd <= 0:
            raise ValueError("notional_usd must be positive")

        return cls(
            id=str(data.get("id", "r_0001")),
            symbol=symbol,
            asset_class=asset_class,
            mode="once",
            condition=Condition(window_minutes, min_increase_pct),
            action=Action("buy", notional_usd),
        )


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
    expected = rule.condition.window_minutes
    if session_key(now, rule.asset_class) is None:
        return Decision(False, "market closed", current_price, None, 0, expected)

    average = window_average(
        bars, now, rule.condition.window_minutes, rule.asset_class, rule.symbol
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

    threshold = average.value * (
        Decimal("1") + rule.condition.min_increase_pct / Decimal("100")
    )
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
        notional = rule.action.notional_usd
        if notional > self.cash:
            raise ValueError("insufficient cash")

        self._sequence += 1
        quantity = notional / fill_price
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
