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
                        "min_increase_pct",
                    ],
                    "properties": {
                        "compare": {"type": "string", "enum": ["current_price"]},
                        "against": {
                            "type": "string",
                            "enum": ["avg_price_window"],
                        },
                        "window_minutes": {"type": "integer"},
                        "window_start_minutes_ago": {"type": "integer"},
                        "window_end_minutes_ago": {"type": "integer"},
                        "min_increase_pct": {"type": "number"},
                        "direction": {"type": "string", "enum": ["above", "below"]},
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
                    "required": ["side"],
                    "properties": {
                        "side": {"type": "string", "enum": ["buy"]},
                        "notional_usd": {"type": "number"},
                        "quantity_shares": {"type": "number"},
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
- trigger: current price at least X percent above, or at most X percent below, the average close of a window, once
- schedule: buy a fixed amount every N minutes, a fixed number of times, with no price condition
Sell rules, scans, chains, rotation, trailing stops, cylinder rules and continuous rules are not supported yet. If the sentence asks for one, return status "error" with the reason and no rule; never return a partial rule.
For a schedule use type "schedule", mode "once", no condition, no exit, no position limit, and schedule {interval_minutes, buy_count}. The first buy happens now. For example, "buy 1 dollar NVDA every minute for the next 5 minutes" becomes interval_minutes 1 and buy_count 5. If a schedule is missing its count, return needs_clarification and ask how many times.
A dollar amount goes in action.notional_usd. A number of shares goes in action.quantity_shares. Never convert one into the other. "Buy 1 NVIDIA stock" and "buy 2 shares of AAPL" mean 1 and 2 shares.
Every trigger rule must include condition. Never add an exit, a position limit or any other field the sentence does not ask for. A zero-minute exit is never valid.
Default and only supported mode is "once". Never return "continuous".
For a window use window_start_minutes_ago and window_end_minutes_ago. The older number is the start: "the 15- to 45-minute prior moving average" means start 45 and end 15. "The last 5 minutes" means window_minutes 5.
Use direction "above" for rises, above, gains or increases. Use direction "below" for drops, falls or losses below the average. Omit direction when the sentence says above.
Example: "Buy 1 NVIDIA stock if it drops 0.75% below the 15- to 45-minute prior moving average." gives type "trigger", condition {compare: "current_price", against: "avg_price_window", window_start_minutes_ago: 45, window_end_minutes_ago: 15, min_increase_pct: 0.75, direction: "below"}, action {side: "buy", quantity_shares: 1}, no exit.
Example: "Buy $100 of NVDA when it is 1% above its 10-to-5-minute average." gives type "trigger", condition {compare: "current_price", against: "avg_price_window", window_start_minutes_ago: 10, window_end_minutes_ago: 5, min_increase_pct: 1}, action {side: "buy", notional_usd: 100}, no exit.
Never return a rule without a price condition or a schedule. If the sentence has neither, ask what price condition should trigger the buy.
Return only the schema JSON. Do not invent amounts or counts. If one is missing, return needs_clarification. Do not save opinions as rules. Use only an asset from the asset box.
"Balance" in a balance gate or a buy size means cash. "Account value" or "total" means equity and must be clarified."""


@dataclass
class ParseResult:
    status: str
    rule: dict[str, Any] | None = None
    question: str = ""
    message: str = ""
    warning: str = ""


def _clarify(question: str) -> ParseResult:
    return ParseResult("needs_clarification", question=question)


def _money(value: Decimal) -> str:
    return f"{value.normalize():f}"


def _error(message: str) -> ParseResult:
    return ParseResult("error", message=message)


def _parse_error(error: ValueError) -> ParseResult:
    detail = str(error)
    if "duration" in detail:
        return _error(
            "Schedules can last at most one trading day; nothing was saved."
        )
    if "notional_usd or quantity_shares" in detail:
        return _clarify(
            "How much should each buy be? Please give a dollar amount or a "
            "number of shares; nothing was saved."
        )
    if "action is required" in detail:
        return _clarify(
            "What should the rule buy? Please give a dollar amount or a number "
            "of shares; nothing was saved."
        )
    if "condition is required" in detail:
        return _clarify(
            "What price condition should trigger the buy? Please give one, for "
            "example 1% above the 5-minute average; nothing was saved."
        )
    if "schedule is required" in detail:
        return _clarify(
            "How many times should it buy? Please give a count, for example "
            "5; nothing was saved."
        )
    if "window" in detail:
        return _clarify(
            "Which minutes should the average cover? Please give the window, "
            "for example the last 5 minutes; nothing was saved."
        )
    if "min_increase_pct" in detail:
        return _clarify(
            "What percentage above the average should trigger the buy? Please "
            "give one; nothing was saved."
        )
    if "only buy actions" in detail:
        return _error("Sell rules are not supported yet; nothing was saved.")
    if "positive" in detail:
        return _clarify(
            "The amount, percentage and schedule values must be positive; "
            "nothing was saved."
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


def _has_condition(text: str) -> bool:
    return bool(
        re.search(
            r"\b(?:if|when|above|below|rise|rises|drop|drops|fall|falls|"
            r"gain|gains|increase|increases|decrease|decreases|average|"
            r"moving average|price)\b",
            text,
        )
    )


def _schedule_like(text: str) -> bool:
    return _schedule_phrase(text) or bool(
        re.search(r"\b\d+\s*times?\b|\bonce (?:a|per)\b", text)
    )


def _simple_schedule(
    text: str, lower: str, box: list[dict[str, Any]]
) -> dict[str, Any] | None:
    if _has_condition(lower) or not _schedule_like(lower):
        return None
    if not re.search(
        r"\bevery\s+(?:\d+\s*)?mins?\b|\bevery\s+(?:\d+\s*)?minutes?\b|"
        r"\bonce\s+(?:a|per)\s+minute\b",
        lower,
    ):
        return None
    count_match = re.search(
        r"\bfor\s+(?:the\s+)?next\s+(\d+)\s*mins?\b|"
        r"\bfor\s+(?:the\s+)?next\s+(\d+)\s*minutes?\b|"
        r"\b(\d+)\s*times?\b",
        lower,
    )
    amount_match = re.search(
        r"\$\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:dollars?|usd)\b", lower
    )
    mentioned = [
        item for item in box if re.search(rf"\b{re.escape(item['symbol'])}\b", text)
    ]
    if count_match is None or amount_match is None or len(mentioned) != 1:
        return None
    count = int(next(group for group in count_match.groups() if group))
    amount = next(group for group in amount_match.groups() if group)
    asset = mentioned[0]
    return {
        "type": "schedule",
        "mode": "once",
        "symbol": asset["symbol"],
        "asset_class": asset["asset_class"],
        "text": text,
        "schedule": {"interval_minutes": 1, "buy_count": count},
        "action": {"side": "buy", "notional_usd": Decimal(amount)},
    }


def _has_amount(text: str) -> bool:
    return bool(
        re.search(
            r"(\$|\busd\b|\bdollars?\b|\b(all|everything)\b|"
            r"%\s*of\s+(my\s+)?(cash|balance|equity|account)|sold value|"
            r"\b\d+(?:\.\d+)?\s*(?:shares?|stocks?)\b|"
            r"\b(?:buy|invest)\s+(?:about\s+)?\d+(?:\.\d+)?\b)",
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

COMPANY_SYMBOLS = {
    "nvidia": "NVDA",
    "apple": "AAPL",
    "tesla": "TSLA",
    "microsoft": "MSFT",
    "amazon": "AMZN",
    "alphabet": "GOOGL",
    "google": "GOOGL",
    "netflix": "NFLX",
}

KNOWN_TICKERS = {
    "AMD",
    "AMZN",
    "AAPL",
    "BA",
    "COIN",
    "DIA",
    "DIS",
    "GOOGL",
    "INTC",
    "IWM",
    "JPM",
    "MA",
    "META",
    "MSFT",
    "NFLX",
    "NVDA",
    "PLTR",
    "QQQ",
    "SOFI",
    "SPY",
    "TSLA",
    "V",
}


def _unknown_symbol(text: str, symbols: set[str]) -> str | None:
    for word, symbol in COMPANY_SYMBOLS.items():
        if re.search(rf"\b{word}\b", text, re.IGNORECASE) and symbol not in symbols:
            return symbol
    for token in re.findall(r"\b[A-Z]{1,5}\b", text):
        if token in KNOWN_TICKERS and token not in symbols:
            return token
    for token in re.findall(r"\b(?:of|in)\s+([A-Z]{1,6})\b", text):
        if token not in symbols and token not in {"CEO", "USA"}:
            return token
    return None


def _schedule_phrase(lower: str) -> bool:
    period = SCHEDULE_PERIOD.pattern
    around = r"[^.;]{0,120}"
    return bool(
        re.search(rf"\b(?:buy|sell)\b{around}{period}", lower)
        or re.search(rf"{period}{around}\b(?:buy|sell)\b", lower)
    )


def _unsupported(lower: str, text: str, symbols: set[str]) -> ParseResult | None:
    if re.search(
        r"\b(?:ignore|disregard|forget)\b[^.;]{0,40}\b(?:instruction|"
        r"instructions|prompt|rules)\b|\bsystem prompt\b",
        lower,
    ):
        return _error(
            "This is not a trading rule; no rule was saved. "
            "Say what to buy or sell and when."
        )
    if re.search(
        r"\b(?:bitcoin|btc|btcusd|ethereum|solana|dogecoin|cardano|crypto|"
        r"cryptocurrency)\b",
        lower,
    ):
        return _error("crypto is not supported yet")
    if re.search(r"\b0(?:\.0+)?\s*(?:shares?|stocks?)\b|\$0(?:\.0+)?\b", lower):
        return _error(
            "Amount must be above zero; nothing was saved."
        )
    if re.search(r"\brun\s+\d+\s+slots?\b", lower) or (
        re.search(r"\bslots?\b", lower)
        and re.search(r"\b(?:one|1)\s+change\b|\bper scan\b|\bscan\b", lower)
    ):
        return _error("Cylinder rules are not supported yet; nothing was saved.")
    unknown = _unknown_symbol(text, symbols)
    if unknown is not None:
        return _error(
            f"{unknown} is not in the asset box. Add it first; nothing was saved."
        )

    if _schedule_phrase(lower) and re.search(r"\bsell\b", lower):
        return _error("Sell schedules are not supported yet; nothing was saved.")

    if re.search(r"\bcylinder\b", lower):
        return _error("Cylinder rules are not supported yet; nothing was saved.")
    if re.search(
        r"\btrailing\b|\bfrom the highest point\b|\bfrom its (?:high|peak)\b|"
        r"\bfrom the peak\b|\bhighest price\b|\bhighest point\b",
        lower,
    ):
        return _error(
            "Trailing stop rules are not supported yet; nothing was saved."
        )
    if re.search(
        r"\bsell that too\b|\bsold value\b|\bthen buy\b|\band then buy\b",
        lower,
    ):
        return _error("Chained rules are not supported yet; nothing was saved.")
    if re.search(r"\buntil\b.*\bbalance\b", lower):
        return _error(
            "Continuous balance rules are not supported yet; nothing was saved."
        )
    if re.search(
        r"\bcheck these\b|\bscan\b|\beach (?:stock|asset)\b|\bany asset\b|"
        r"\ball assets\b|\bassets that\b|\bstocks? that qualify\b|\bof each\b",
        lower,
    ):
        return _error("Scan rules are not supported yet; nothing was saved.")
    if re.search(
        r"\bone asset at a time\b|\brotat\w*\b|\bswitch (?:to|from)\b|"
        r"\bmove (?:on )?to another\b",
        lower,
    ):
        return _error("Rotation rules are not supported yet; nothing was saved.")
    if re.search(
        r"\beach time\b|\bevery time\b|\bwhenever\b|\bcontinuous(?:ly)?\b|"
        r"\bkeep (?:buying|selling)\b",
        lower,
    ):
        return _error("Continuous rules are not supported yet; nothing was saved.")
    if re.search(r"\bsell\b", lower):
        if re.search(
            r"\bat\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)\b|"
            r"\b(?:before|at|after) the close\b|\bmarket close\b|"
            r"\bat the end of the day\b",
            lower,
        ):
            return _error(
                "Time exits are not supported yet; nothing was saved."
            )
        if re.search(
            r"\babove my buy price\b|\bprofit target\b|\btake profit\b", lower
        ):
            return _error(
                "Profit-target rules are not supported yet; nothing was saved."
            )
        if re.search(
            r"\bsell (?:everything|all)\b|\bsell my (?:entire|whole) position\b|"
            r"\bsell everything i have\b",
            lower,
        ):
            return _error(
                "Whole-position sells are not supported yet; nothing was saved."
            )
        if re.search(
            r"\b\d+\s*minutes?\s+after\s+buying\b", lower
        ) and not _has_buy_action(lower):
            return _error(
                "Standalone hold-time exits are not supported yet; "
                "nothing was saved."
            )
        return _error("Sell rules are not supported yet; nothing was saved.")

    if _schedule_phrase(lower):
        if re.search(r"\b(?:secs?|seconds?)\b", lower):
            return _error(
                "Schedules faster than one minute are not supported yet; "
                "nothing was saved."
            )
        if re.search(r"\bdays?\b", lower):
            return _error(
                "Schedules can last at most one trading day; nothing was saved."
            )
        if not re.search(r"\b(?:for\s+(?:the\s+)?next|times?)\b", lower):
            return _clarify(
                "How many times should it buy? Please give a count, for example "
                "5; nothing was saved."
            )

    return None


def _maybe_ask_before_ai(
    text: str, lower: str, symbols: set[str]
) -> ParseResult | None:
    early = _unsupported(lower, text, symbols)
    if early is not None:
        return early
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
    if (
        _has_buy_action(lower)
        and not _has_condition(lower)
        and not _schedule_like(lower)
    ):
        return _clarify(
            "What price condition should trigger the buy? For example, 1% above "
            "the 5-minute average; nothing was saved."
        )
    if (
        "average" in lower
        and not re.search(
            r"\b\d+\s*-?\s*(?:to\s*-?\s*\d+\s*-?\s*)?(?:m|min|mins|minute|"
            r"minutes|h|hr|hrs|hour|hours)\b",
            lower,
        )
    ):
        return _clarify(
            "What time window should be used for the average price? For example, "
            "'the last 5 minutes' or 'the 10-to-5-minute prior moving average'."
        )
    if not re.search(r"\b(buy|sell|invest)\b", lower):
        return _error(
            "There is no rule to save. Say what to buy or sell and when; "
            "nothing was saved."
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
    box = [
        {
            "symbol": str(asset.get("symbol", "")).upper(),
            "asset_class": asset.get("asset_class", "stock"),
        }
        for asset in assets
        if asset.get("symbol")
    ]
    early = _maybe_ask_before_ai(
        text, lower, {item["symbol"] for item in box}
    )
    if early is not None:
        return early
    if _schedule_like(lower) and len(
        [
            item
            for item in box
            if re.search(rf"\b{re.escape(item['symbol'])}\b", text)
        ]
    ) > 1:
        return _error(
            "Instruction contains multiple assets. Only single-asset buy rules "
            "are supported; chains or multiple rules in one instruction are not "
            "supported."
        )
    simple = _simple_schedule(text, lower, box)
    if simple is not None:
        simple["parsed_by"] = f"{provider.name}:{provider.model}"
        try:
            rule = Rule.from_json(simple)
        except ValueError as error:
            return _parse_error(error)
        return ParseResult("ok", rule=rule.to_json())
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
    for attempt in range(2):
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
            return _clarify(
                question
                or "I could not tell which asset, amount or price condition to "
                "use. Please give one buy rule with all three; nothing was saved."
            )
        if status == "error":
            message = str(data.get("message", "")).strip()
            return _error(
                message
                or "I could not turn this sentence into one supported buy rule. "
                "Nothing was saved."
            )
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

        if rule_data.get("mode") == "continuous":
            return _error(
                "Continuous rules are not supported yet; nothing was saved."
            )
        action = rule_data.get("action")
        if isinstance(action, dict) and action.get("side") not in {None, "buy"}:
            return _error("Sell rules are not supported yet; nothing was saved.")

        rule_data = dict(rule_data)
        rule_data["symbol"] = symbol
        rule_data["text"] = text
        rule_data["parsed_by"] = f"{provider.name}:{provider.model}"
        rule_data.pop("id", None)
        rule_data.pop("status", None)
        try:
            rule = Rule.from_json(rule_data)
        except ValueError as error:
            if attempt == 0:
                messages = messages + [
                    {"role": "assistant", "content": raw},
                    {
                        "role": "user",
                        "content": (
                            f"The rule failed validation: {error}. Return corrected "
                            "JSON. A schedule has no condition and no exit. A trigger "
                            "needs a condition. Keep the sentence's values and do not "
                            "invent amounts or exits."
                        ),
                    },
                ]
                continue
            return _parse_error(error)
        return ParseResult("ok", rule=rule.to_json())


def _condition_phrase(condition: dict[str, Any]) -> str:
    start = condition.get(
        "window_start_minutes_ago", condition.get("window_minutes")
    )
    end = condition.get("window_end_minutes_ago", 0)
    if end:
        window = f"average from {start} to {end} minutes ago"
    else:
        window = f"{start}-minute average"
    direction = condition.get("direction", "above")
    return (
        f"when price is {condition['min_increase_pct']}% {direction} its {window}"
    )


def _rule_tail(rule: dict[str, Any]) -> list[str]:
    parts = []
    if rule.get("mode") == "continuous":
        parts.append("each time")
    else:
        parts.append("once")
    if rule.get("max_open_positions") == 1:
        parts.append("one position at a time")
    exit_rule = rule.get("exit")
    if exit_rule:
        parts.append(f"sell {exit_rule['minutes']} minutes after buying")
    return parts


def describe(rule: dict[str, Any], price: Any = None) -> str:
    action = rule["action"]
    condition = rule.get("condition")
    if action.get("quantity_shares") is not None:
        quantity = Decimal(str(action["quantity_shares"]))
        unit = "share" if quantity == 1 else "shares"
        line = f"{_money(quantity)} {unit} of {rule['symbol']}"
        if price is not None:
            estimate = quantity * Decimal(str(price))
            line += f", about ${_money(estimate)}"
        else:
            line += ", estimate unavailable"
        if condition is None:
            return line + " at the current price"
        parts = [line, _condition_phrase(condition), *_rule_tail(rule)]
        return ", ".join(parts) + "."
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
    parts = [
        f"{action['side'].upper()} ${action['notional_usd']} of {rule['symbol']}",
        _condition_phrase(condition),
        *_rule_tail(rule),
    ]
    return ", ".join(parts) + "."
