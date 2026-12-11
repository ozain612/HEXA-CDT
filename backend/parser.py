from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from backend.ai import AiError, Provider, chat
from backend.rules import Rule

Caller = Callable[[list[dict[str, str]], dict[str, Any] | None], str]

RULE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["status"],
    "properties": {
        "status": {
            "type": "string",
            "enum": ["ok", "needs_clarification", "error"],
        },
        "question": {"type": "string"},
        "message": {"type": "string"},
        "rule": {
            "type": ["object", "null"],
            "additionalProperties": False,
            "required": [
                "type",
                "mode",
                "symbol",
                "asset_class",
                "action",
            ],
            "properties": {
                "type": {"type": "string", "enum": ["trigger", "schedule"]},
                "mode": {"type": "string", "enum": ["once", "continuous"]},
                "symbol": {"type": "string"},
                "asset_class": {"type": "string", "enum": ["stock", "crypto"]},
                "max_open_positions": {"type": ["integer", "null"], "minimum": 1},
                "text": {"type": "string"},
                "condition": {
                    "type": ["object", "null"],
                    "additionalProperties": False,
                    "required": [
                        "compare",
                        "against",
                        "window_minutes",
                        "min_increase_pct",
                    ],
                    "properties": {
                        "compare": {"type": "string", "enum": ["current_price"]},
                        "against": {
                            "type": "string",
                            "enum": ["avg_price_window"],
                        },
                        "window_minutes": {"type": "integer"},
                        "min_increase_pct": {"type": "number"},
                    },
                },
                "schedule": {
                    "type": ["object", "null"],
                    "additionalProperties": False,
                    "required": ["interval_minutes", "buy_count"],
                    "properties": {
                        "interval_minutes": {"type": "integer", "minimum": 1},
                        "buy_count": {"type": "integer", "minimum": 1},
                    },
                },
                "action": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["side", "notional_usd"],
                    "properties": {
                        "side": {"type": "string", "enum": ["buy"]},
                        "notional_usd": {"type": "number"},
                    },
                },
                "exit": {
                    "type": ["object", "null"],
                    "additionalProperties": False,
                    "required": ["type", "minutes"],
                    "properties": {
                        "type": {"type": "string", "enum": ["hold_minutes"]},
                        "minutes": {"type": "integer"},
                    },
                },
            },
        },
    },
}

SYSTEM_PROMPT = """You convert one trading instruction into one JSON rule.
You never decide whether to trade. You only parse.
The supported rules are single-asset buys:
- trigger: current price at least X percent above the average close of the last N minutes
- schedule: buy a fixed dollar amount every N minutes, a fixed number of times, with no price condition
Trigger rules run once or continuously and may have a hold-minutes exit and position limit.
For a schedule use type "schedule", mode "once", no condition, and schedule {interval_minutes, buy_count}. The first buy happens now. For example, "buy 1 dollar NVDA every minute for the next 5 minutes" becomes interval_minutes 1 and buy_count 5. If a schedule is missing its count, return needs_clarification and ask how many times.
Return only the schema JSON. Do not invent amounts or counts. If one is missing, return needs_clarification. Do not save opinions as rules. Use only an asset from the asset box.
"Balance" in a balance gate or a buy size means cash. "Account value" or "total" means equity and must be clarified."""


@dataclass
class ParseResult:
    status: str
    rule: dict[str, Any] | None = None
    question: str = ""
    message: str = ""


def _clarify(question: str) -> ParseResult:
    return ParseResult("needs_clarification", question=question)


def _money(value: Decimal) -> str:
    return f"{value.normalize():f}"


def _error(message: str) -> ParseResult:
    return ParseResult("error", message=message)


def _parse_error(error: ValueError) -> ParseResult:
    detail = str(error)
    if "required" in detail or "must be positive" in detail:
        return _clarify(
            "A required amount is missing. Please give the missing dollar amount "
            "or percentage; nothing was saved."
        )
    return _error(f"The rule could not be validated: {detail}. Nothing was saved.")


def _strip_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        first_newline = text.find("\n")
        if first_newline >= 0:
            text = text[first_newline + 1 :]
        if text.endswith("```"):
            text = text[:-3]
    return text.strip()


def _has_buy_action(text: str) -> bool:
    return bool(re.search(r"\b(?:buy|invest)\b(?!\s+price)", text))


def _has_amount(text: str) -> bool:
    return bool(
        re.search(
            r"(\$|\busd\b|\bdollars?\b|\b(all|everything)\b|"
            r"%\s*of\s+(my\s+)?(cash|balance|equity|account)|sold value)",
            text,
        )
    )


def _balance_is_cash(lower: str) -> bool:
    amount = r"\$?\d[\d,]*(?:\.\d+)?"
    balance = r"(?:the\s+|my\s+)?(?:brokerage\s+|account\s+)*balance"
    size = rf"\d+(?:\.\d+)?\s*%\s*of\s+{balance}\b"
    gate = rf"\b{balance}\s+(?:is\s+)?(?:at\s+least|under|below|above|over)\s+{amount}"
    return bool(re.search(size, lower) or re.search(gate, lower))


SCHEDULE_PERIOD = re.compile(
    r"\bevery\s+(?:\d+\s*)?(?:mins?|minutes?|hrs?|hours?|secs?|seconds?|days?)\b"
)


def _schedule_phrase(lower: str) -> bool:
    period = SCHEDULE_PERIOD.pattern
    around = r"[^.;]{0,120}"
    return bool(
        re.search(rf"\b(?:buy|sell)\b{around}{period}", lower)
        or re.search(rf"{period}{around}\b(?:buy|sell)\b", lower)
    )


def _maybe_ask_before_ai(text: str, lower: str) -> ParseResult | None:
    if _schedule_phrase(lower):
        if re.search(r"\bsell\b", lower):
            return _error(
                "Sell schedules are not supported yet; nothing was saved."
            )
        if re.search(r"\b(?:secs?|seconds?)\b", lower):
            return _error(
                "Schedules faster than one minute are not supported yet; "
                "nothing was saved."
            )
        if re.search(r"\bdays?\b", lower):
            return _error(
                "Schedules must be shorter than one day; nothing was saved."
            )
        if not re.search(r"\b(?:for\s+(?:the\s+)?next|times?)\b", lower):
            return _clarify(
                "How many times should it buy? Please give a count, for example "
                "5; nothing was saved."
            )
    if re.search(r"\b(?:account\s+value|total)\b", lower):
        return _clarify(
            "Do you mean cash or the total account value (equity)? "
            "Please say which one; nothing was saved."
        )
    if re.search(r"\bbalance\b", lower) and not _balance_is_cash(lower):
        return _clarify(
            "Do you mean cash or the total account value (equity)? "
            "Please say which one; nothing was saved."
        )
    if re.search(r"\bor\b", lower):
        return _clarify(
            "Which price should the rule use? Please give one trigger, for example "
            "the 5-minute average; nothing was saved."
        )
    if _has_buy_action(lower) and not _has_amount(lower):
        return _clarify(
            "How much should each buy be? Please give a dollar amount, for example "
            "$100; nothing was saved."
        )
    if not re.search(r"\b(buy|sell|invest)\b", lower):
        return _clarify(
            "There is no action to save. What should the rule buy or sell?"
        )
    return None


def parse_sentence(
    sentence: str,
    provider: Provider,
    assets: list[dict[str, Any]],
    caller: Caller | None = None,
) -> ParseResult:
    text = sentence.strip()
    if not text:
        return _clarify("Type an instruction first.")
    lower = text.lower()
    early = _maybe_ask_before_ai(text, lower)
    if early is not None:
        return early

    box = [
        {
            "symbol": str(asset.get("symbol", "")).upper(),
            "asset_class": asset.get("asset_class", "stock"),
        }
        for asset in assets
        if asset.get("symbol")
    ]
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": f"Asset box: {json.dumps(box)}\nInstruction: {text}",
        },
    ]
    response_format = {
        "type": "json_schema",
        "json_schema": {
            "name": "tdprt_rule",
            "strict": True,
            "schema": RULE_SCHEMA,
        },
    }
    try:
        raw = (
            caller(messages, response_format)
            if caller is not None
            else chat(provider, messages, response_format)
        )
    except AiError as error:
        return _error(f"The AI provider failed: {error}. Nothing was saved.")

    try:
        data = json.loads(_strip_fence(raw))
    except (TypeError, ValueError):
        return _error("The AI reply was not valid JSON. Nothing was saved.")
    if not isinstance(data, dict):
        return _error("The AI reply was not a JSON object. Nothing was saved.")

    status = data.get("status")
    if status == "needs_clarification":
        question = str(data.get("question", "")).strip()
        return _clarify(question or "The instruction needs more detail. Nothing was saved.")
    if status == "error":
        message = str(data.get("message", "")).strip()
        return _error(message or "The instruction could not be parsed. Nothing was saved.")
    if status != "ok":
        return _error("The AI reply had an unknown status. Nothing was saved.")

    rule_data = data.get("rule")
    if not isinstance(rule_data, dict):
        return _error("The AI reply had no rule. Nothing was saved.")
    if rule_data.get("asset_class", "stock") == "crypto":
        return _error("crypto is not supported yet")
    symbol = str(rule_data.get("symbol", "")).strip().upper()
    if not symbol:
        return _clarify("Which asset should the rule use? Nothing was saved.")
    if symbol not in {item["symbol"] for item in box}:
        return _error(
            "That asset is not in the asset box. Add it first; nothing was saved."
        )

    rule_data = dict(rule_data)
    rule_data["symbol"] = symbol
    rule_data["text"] = text
    rule_data["parsed_by"] = f"{provider.name}:{provider.model}"
    rule_data.pop("id", None)
    rule_data.pop("status", None)
    try:
        rule = Rule.from_json(rule_data)
    except ValueError as error:
        return _parse_error(error)
    return ParseResult("ok", rule=rule.to_json())


def describe(rule: dict[str, Any]) -> str:
    action = rule["action"]
    if rule.get("type") == "schedule":
        schedule = rule["schedule"]
        count = schedule["buy_count"]
        interval = schedule["interval_minutes"]
        amount = Decimal(str(action["notional_usd"]))
        buys = "buy" if count == 1 else "buys"
        cadence = "one per minute" if interval == 1 else f"one every {interval} minutes"
        return (
            f"{count} {buys} of ${_money(amount)} in {rule['symbol']}, "
            f"{cadence}, total ${_money(amount * count)}"
        )
    condition = rule["condition"]
    parts = [
        f"{action['side'].upper()} ${action['notional_usd']} of {rule['symbol']}",
        f"when price is {condition['min_increase_pct']}% above its "
        f"{condition['window_minutes']}-minute average",
    ]
    if rule.get("mode") == "continuous":
        parts.append("each time")
    else:
        parts.append("once")
    if rule.get("max_open_positions") == 1:
        parts.append("one position at a time")
    exit_rule = rule.get("exit")
    if exit_rule:
        parts.append(f"sell {exit_rule['minutes']} minutes after buying")
    return ", ".join(parts) + "."
