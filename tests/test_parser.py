import json
from pathlib import Path

import pytest

from backend.ai import Provider
from backend.parser import describe, parse_sentence
from backend.rules import Rule

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "fixtures" / "parser_golden.json"
PROVIDER = Provider(id="mock", name="Mock", base_url="http://localhost", model="mock")


def test_golden_parser_set():
    cases = json.loads(GOLDEN.read_text(encoding="utf-8"))["cases"]
    assert len(cases) >= 14

    for case in cases:
        assets = case.get("assets", [{"symbol": "NVDA", "asset_class": "stock"}])
        def caller(messages, response_format, case=case):
            return json.dumps(case["ai"])

        result = parse_sentence(case["sentence"], PROVIDER, assets, caller=caller)

        assert result.status == case["expect"]["status"], case["name"]
        if result.status == "ok":
            expected = case["expect"]["rule"]
            for key, value in expected.items():
                assert result.rule[key] == value, (case["name"], key)
            assert result.rule["text"] == case["sentence"]
            assert result.rule["parsed_by"] == "Mock:mock"
        elif "message" in case["expect"]:
            assert case["expect"]["message"] in (result.message or result.question)


def test_schema_rejects_unknown_fields():
    raw = {
        "type": "trigger",
        "symbol": "NVDA",
        "condition": {
            "against": "avg_price_window",
            "window_minutes": 5,
            "min_increase_pct": 1,
        },
        "action": {"side": "buy", "notional_usd": 100},
        "extra": "not allowed",
    }

    with pytest.raises(ValueError, match="unknown rule field"):
        Rule.from_json(raw)


def test_schema_accepts_continuous_and_position_limit():
    raw = {
        "type": "trigger",
        "symbol": "NVDA",
        "mode": "continuous",
        "max_open_positions": 1,
        "condition": {
            "against": "avg_price_window",
            "window_minutes": 30,
            "min_increase_pct": 0.5,
        },
        "action": {"side": "buy", "notional_usd": 100},
        "exit": {"type": "hold_minutes", "minutes": 30},
    }

    rule = Rule.from_json(raw)

    assert rule.mode == "continuous"
    assert rule.max_open_positions == 1
    assert rule.exit is not None
    assert rule.exit.minutes == 30


def test_schedule_description_states_count_amount_and_total():
    rule = Rule.from_json(
        {
            "type": "schedule",
            "symbol": "NVDA",
            "schedule": {"interval_minutes": 1, "buy_count": 5},
            "action": {"side": "buy", "notional_usd": 1},
        }
    )

    assert describe(rule.to_json()) == "5 buys of $1 in NVDA, one per minute, total $5"


def test_crypto_is_rejected():
    assets = [{"symbol": "BTCUSD", "asset_class": "crypto"}]
    reply = {
        "status": "ok",
        "rule": {
            "type": "trigger",
            "mode": "once",
            "symbol": "BTCUSD",
            "asset_class": "crypto",
            "condition": {
                "compare": "current_price",
                "against": "avg_price_window",
                "window_minutes": 5,
                "min_increase_pct": 1,
            },
            "action": {"side": "buy", "notional_usd": 100},
        },
    }

    result = parse_sentence(
        "Buy $100 of BTCUSD when it is 1% above its 5-minute average.",
        PROVIDER,
        assets,
        caller=lambda messages, response_format: json.dumps(reply),
    )

    assert result.status == "error"
    assert result.message == "crypto is not supported yet"
    assert result.rule is None
