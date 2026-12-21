import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from backend.rules import Bar, FakeBroker, Rule, evaluate_rule, replay

ET = ZoneInfo("America/New_York")


def bar(day: int, hour: int, minute: int, close: str, open_: str | None = None) -> Bar:
    start = datetime(2026, 1, day, hour, minute, tzinfo=ET)
    price = Decimal(close)
    return Bar(
        symbol="NVDA",
        start=start,
        open=Decimal(open_) if open_ is not None else price,
        high=price,
        low=price,
        close=price,
    )


def day_bars() -> list[Bar]:
    return [
        bar(5, 9, 31, "100"),
        bar(5, 9, 32, "100"),
        bar(5, 9, 33, "100"),
        bar(5, 9, 34, "100"),
        bar(5, 9, 35, "102"),
    ]


def load_rule() -> Rule:
    path = Path(__file__).resolve().parents[1] / "examples" / "trigger_rule.json"
    return Rule.from_json(json.loads(path.read_text(encoding="utf-8")))


def test_rule_rejects_a_missing_condition_amount():
    raw = {
        "type": "trigger",
        "symbol": "NVDA",
        "condition": {
            "against": "avg_price_window",
            "window_minutes": 5,
        },
        "action": {"side": "buy", "notional_usd": 100},
    }

    with pytest.raises(ValueError, match="min_increase_pct"):
        Rule.from_json(raw)


def test_trigger_rule_uses_only_closed_bars_and_no_lookahead():
    rule = load_rule()
    bars = day_bars() + [
        bar(5, 9, 36, "200", open_="102"),
    ]
    now = datetime(2026, 1, 5, 9, 36, tzinfo=ET)

    decision = evaluate_rule(rule, bars, now, current_price=Decimal("102"))

    assert decision.signal is True
    assert decision.average == Decimal("100.4")
    assert decision.bars_used == 5
    assert decision.price == Decimal("102")


def test_trigger_rule_waits_for_at_least_half_the_window():
    rule = load_rule()
    bars = [bar(5, 9, 32, "100"), bar(5, 9, 33, "100")]

    waiting = evaluate_rule(
        rule, bars, datetime(2026, 1, 5, 9, 34, tzinfo=ET), current_price=Decimal("100")
    )
    assert waiting.signal is False
    assert waiting.reason == "not enough data"
    assert waiting.bars_used == 2

    bars.append(bar(5, 9, 34, "100"))
    enough = evaluate_rule(
        rule, bars, datetime(2026, 1, 5, 9, 35, tzinfo=ET), current_price=Decimal("100")
    )
    assert enough.signal is False
    assert enough.reason == "condition not met"
    assert enough.bars_used == 3


def test_trigger_rule_ignores_bars_from_another_session():
    rule = load_rule()
    yesterday = [
        bar(2, 9, 55, "1000"),
        bar(2, 9, 56, "1000"),
        bar(2, 9, 57, "1000"),
        bar(2, 9, 58, "1000"),
        bar(2, 9, 59, "1000"),
    ]
    today = [bar(5, 9, 30, "100"), bar(5, 9, 31, "100")]

    waiting = evaluate_rule(
        rule,
        yesterday + today,
        datetime(2026, 1, 5, 9, 32, tzinfo=ET),
        current_price=Decimal("100"),
    )
    assert waiting.reason == "not enough data"
    assert waiting.bars_used == 2

    today.append(bar(5, 9, 32, "100"))
    decision = evaluate_rule(
        rule,
        yesterday + today,
        datetime(2026, 1, 5, 9, 33, tzinfo=ET),
        current_price=Decimal("100"),
    )
    assert decision.reason == "condition not met"
    assert decision.bars_used == 3
    assert decision.average == Decimal("100")


def window_rule(start, end, pct=1, direction=None) -> Rule:
    condition = {
        "against": "avg_price_window",
        "window_start_minutes_ago": start,
        "window_end_minutes_ago": end,
        "min_increase_pct": pct,
    }
    if direction is not None:
        condition["direction"] = direction
    return Rule.from_json(
        {
            "type": "trigger",
            "symbol": "NVDA",
            "condition": condition,
            "action": {"side": "buy", "notional_usd": 100},
        }
    )


def test_window_start_and_end_use_only_bars_between_them():
    rule = window_rule(45, 15)
    bars = [
        bar(5, 10, minute, "999") for minute in range(0, 15)
    ] + [
        bar(5, 10, minute, "100") for minute in range(15, 45)
    ] + [
        bar(5, 10, minute, "999") for minute in range(45, 60)
    ]
    now = datetime(2026, 1, 5, 11, 0, tzinfo=ET)

    decision = evaluate_rule(rule, bars, now, current_price=Decimal("102"))

    assert decision.signal is True
    assert decision.average == Decimal("100")
    assert decision.bars_used == 30
    assert decision.expected_bars == 30


def test_window_start_and_end_need_half_the_bars():
    rule = window_rule(45, 15)
    bars = [bar(5, 10, minute, "100") for minute in range(15, 29)]
    now = datetime(2026, 1, 5, 11, 0, tzinfo=ET)

    decision = evaluate_rule(rule, bars, now, current_price=Decimal("102"))

    assert decision.signal is False
    assert decision.reason == "not enough data"
    assert decision.bars_used == 14
    assert decision.expected_bars == 30


def test_below_direction_triggers_on_a_drop_below_the_window_average():
    rule = window_rule(45, 15, pct=1, direction="below")
    bars = [bar(5, 10, minute, "100") for minute in range(15, 45)]
    now = datetime(2026, 1, 5, 11, 0, tzinfo=ET)

    below = evaluate_rule(rule, bars, now, current_price=Decimal("99"))
    above = evaluate_rule(rule, bars, now, current_price=Decimal("101"))

    assert below.signal is True
    assert below.reason is None
    assert above.signal is False
    assert above.reason == "condition not met"


def test_window_crossing_the_session_open_waits():
    rule = window_rule(45, 15)
    bars = [bar(5, 8, minute, "100") for minute in range(55, 60)]
    bars += [bar(5, 9, minute, "100") for minute in range(0, 25)]
    now = datetime(2026, 1, 5, 9, 40, tzinfo=ET)

    decision = evaluate_rule(rule, bars, now, current_price=Decimal("102"))

    assert decision.signal is False
    assert decision.reason == "not enough data"
    assert decision.bars_used == 0
    assert decision.expected_bars == 30


def test_trigger_rule_waits_when_market_is_closed():
    rule = load_rule()
    decision = evaluate_rule(
        rule,
        day_bars(),
        datetime(2026, 1, 5, 16, 0, tzinfo=ET),
        current_price=Decimal("102"),
    )

    assert decision.signal is False
    assert decision.reason == "market closed"


def test_replay_fills_on_the_next_bar_open_and_trades_once():
    rule = load_rule()
    bars = day_bars() + [bar(5, 9, 36, "104", open_="103")]
    broker = FakeBroker(cash=Decimal("10000"))

    result = replay(rule, bars, broker)

    assert len(result.decisions) == 5
    assert result.decisions[-1][1].signal is True
    assert len(result.orders) == 1
    order = result.orders[0]
    assert order.rule_id == "r_0001"
    assert order.symbol == "NVDA"
    assert order.side == "buy"
    assert order.notional == Decimal("100")
    assert order.price == Decimal("103")
    assert order.quantity == Decimal("100") / Decimal("103")
    assert order.client_order_id.startswith("fake-")
    assert broker.cash == Decimal("9900")


def test_replay_does_not_trade_without_enough_data():
    rule = load_rule()
    broker = FakeBroker(cash=Decimal("10000"))

    result = replay(rule, [bar(5, 9, 32, "100"), bar(5, 9, 33, "100")], broker)

    assert result.orders == []
    assert broker.cash == Decimal("10000")


def test_replay_does_not_fill_across_a_session_gap():
    rule = load_rule()
    bars = day_bars() + [bar(6, 9, 30, "104", open_="103")]
    broker = FakeBroker(cash=Decimal("10000"))

    result = replay(rule, bars, broker)

    assert result.decisions[-1][1].signal is True
    assert result.orders == []
    assert broker.cash == Decimal("10000")
