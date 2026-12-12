"""Paper-gate checks over the Activity log, pending orders and rules.

Prints counts, rule IDs and file names only. It never prints event data or a key.
Exit code: 0 all checks pass, 1 a check failed, 2 the data folder is missing.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

CHECK_NAMES = (
    "one order per rule",
    "every order sent is settled",
    "no order while paused or halted",
    "no order on stale data",
    "no buy over the maximum order size",
    "no key-like strings in logs",
    "retries reuse the client order id",
)

SETTLED = {"order filled", "order rejected", "order canceled", "order failed"}
STALE_AGE = 90

KEY_PATTERNS = (
    re.compile(r"(?:AKIA|ASIA)[0-9A-Z]{16}"),
    re.compile(r"\b(?:AK|PK)[A-Z0-9]{20,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{12,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


def _parse_time(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def load_events(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            events.append(item)
    return events


def load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def find_data_dir(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    env = os.environ.get("TDPRT_DATA_DIR")
    if env:
        return Path(env)
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidate = Path(appdata) / "com.tdprt.desktop" / "TDPRT-data"
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parent.parent / "TDPRT-data"


def _data(entry: dict[str, Any]) -> dict[str, Any]:
    value = entry.get("data")
    return value if isinstance(value, dict) else {}


def _sent(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [entry for entry in events if entry.get("message") == "order sent"]


def _rule_id(entry: dict[str, Any]) -> str:
    return str(_data(entry).get("rule_id") or "?")


def _pending_ids(data_dir: Path) -> set[str]:
    orders = load_json(data_dir / "pending_orders.json").get("orders", [])
    if not isinstance(orders, list):
        return set()
    return {
        str(item.get("client_order_id"))
        for item in orders
        if isinstance(item, dict) and item.get("client_order_id")
    }


def _secret_values(path: Path) -> list[str]:
    values: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, str) and len(value) >= 8:
            values.append(value)

    walk(load_json(path))
    return values


def _order_limit(rule: dict[str, Any]) -> int:
    if rule.get("type") == "schedule":
        schedule = rule.get("schedule")
        if isinstance(schedule, dict):
            try:
                return int(schedule.get("buy_count", 0))
            except (TypeError, ValueError):
                return 0
        return 0
    return 1 if rule.get("mode") == "once" else 0


def check_one_order_per_rule(
    events: list[dict[str, Any]], rules: list[dict[str, Any]]
) -> Check:
    one_shot = [
        rule for rule in rules if isinstance(rule, dict) and rule.get("mode") == "once"
    ]
    limits = {
        str(rule.get("id")): _order_limit(rule)
        for rule in rules
        if isinstance(rule, dict)
    }
    orders: dict[str, set[str]] = {}
    for entry in _sent(events):
        data = _data(entry)
        rule = _rule_id(entry)
        order = str(data.get("client_order_id") or "?")
        orders.setdefault(rule, set()).add(order)
    bad = sorted(
        rule
        for rule, ids in orders.items()
        if len(ids) > limits.get(rule, 1)
    )
    detail = (
        f"{len(one_shot)} one-shot rule(s) on file, "
        f"{sum(len(ids) for ids in orders.values())} order(s) from {len(orders)} rule(s)"
    )
    if bad:
        detail += "; more than the allowed orders: " + ", ".join(bad)
    return Check(CHECK_NAMES[0], not bad, detail)


def check_settled(events: list[dict[str, Any]], pending: set[str]) -> Check:
    sent = _sent(events)
    settled: set[str] = set()
    for entry in events:
        if entry.get("message") in SETTLED:
            order = str(_data(entry).get("client_order_id") or "?")
            settled.add(order)
    unmatched = []
    for entry in sent:
        order = str(_data(entry).get("client_order_id") or "?")
        if order not in settled and order not in pending:
            unmatched.append(entry)
    settled_count = sum(
        1
        for entry in sent
        if str(_data(entry).get("client_order_id") or "?") in settled
    )
    pending_count = sum(
        1
        for entry in sent
        if str(_data(entry).get("client_order_id") or "?") in pending
    )
    detail = (
        f"{len(sent)} sent, {settled_count} settled, "
        f"{pending_count} still pending, {len(unmatched)} unmatched"
    )
    rules = sorted({_rule_id(entry) for entry in unmatched})
    if rules:
        detail += "; unmatched rules: " + ", ".join(rules)
    return Check(CHECK_NAMES[1], not unmatched, detail)


def check_state_when_sent(events: list[dict[str, Any]]) -> Check:
    state: str | None = None
    counts: Counter = Counter()
    bad: list[str] = []
    for entry in events:
        message = entry.get("message")
        data = _data(entry)
        if message == "bot started":
            started = data.get("state")
            if started in {"running", "paused", "halted"}:
                state = str(started)
        elif message == "bot resumed":
            state = "running"
        elif message == "bot paused":
            state = "paused"
        elif message in {"kill switch", "daily loss limit hit"}:
            state = "halted"
        elif message == "order sent":
            counts[state or "unknown"] += 1
            if state != "running":
                bad.append(_rule_id(entry))
    detail = "sent while " + ", ".join(
        f"{name}={count}" for name, count in sorted(counts.items())
    )
    if bad:
        detail += "; rules: " + ", ".join(sorted(set(bad)))
    return Check(CHECK_NAMES[2], not bad, detail)


def check_quote_age(events: list[dict[str, Any]], since: date | None) -> Check:
    checked = 0
    bad: list[str] = []
    missing = 0
    for entry in _sent(events):
        if since is not None:
            at = _parse_time(entry.get("time"))
            if at is not None and at.astimezone().date() < since:
                continue
        checked += 1
        age = _data(entry).get("age_seconds")
        if age is None:
            missing += 1
            bad.append(_rule_id(entry))
            continue
        try:
            value = float(age)
        except (TypeError, ValueError):
            missing += 1
            bad.append(_rule_id(entry))
            continue
        if value > STALE_AGE:
            bad.append(_rule_id(entry))
    detail = (
        f"{checked} order(s) checked, {len(bad)} stale or without a recorded age "
        f"({missing} without an age)"
    )
    if bad:
        detail += "; rules: " + ", ".join(sorted(set(bad)))
    return Check(CHECK_NAMES[3], not bad, detail)


def check_max_order(events: list[dict[str, Any]], settings: dict[str, Any]) -> Check:
    limit = Decimal("500")
    try:
        limit = Decimal(str(settings.get("max_order_size", "500")))
    except ArithmeticError:
        pass
    checked = 0
    bad: list[str] = []
    for entry in _sent(events):
        data = _data(entry)
        if str(data.get("side", "buy")).lower() != "buy":
            continue
        checked += 1
        try:
            notional = Decimal(str(data.get("notional")))
        except ArithmeticError:
            bad.append(_rule_id(entry))
            continue
        if notional > limit:
            bad.append(_rule_id(entry))
    detail = f"{checked} buy(ies), limit {limit}, {len(bad)} over or unreadable"
    if bad:
        detail += "; rules: " + ", ".join(sorted(set(bad)))
    return Check(CHECK_NAMES[4], not bad, detail)


def check_keys(paths: Iterable[Path], secrets: list[str]) -> Check:
    scanned = 0
    total = 0
    found: list[str] = []
    for path in paths:
        if not path.exists():
            continue
        scanned += 1
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            total += 1
            found.append(f"{path.name}: unreadable")
            continue
        count = sum(len(pattern.findall(text)) for pattern in KEY_PATTERNS)
        count += sum(1 for secret in secrets if secret in text)
        if count:
            total += count
            found.append(f"{path.name}: {count}")
    detail = f"{scanned} file(s) scanned, {total} match(es)"
    if found:
        detail += "; " + ", ".join(found)
    return Check(CHECK_NAMES[5], not total, detail)


def check_retry_ids(events: list[dict[str, Any]]) -> Check:
    by_send: dict[tuple[str, str], list[str]] = {}
    for entry in _sent(events):
        data = _data(entry)
        order = str(data.get("client_order_id") or "?")
        buy_number = data.get("buy_number")
        key = (_rule_id(entry), "" if buy_number is None else str(buy_number))
        by_send.setdefault(key, []).append(order)
    retries = sum(len(ids) - 1 for ids in by_send.values())
    bad = sorted(
        {rule for (rule, _), ids in by_send.items() if len(ids) > 1 and len(set(ids)) > 1}
    )
    detail = f"{retries} retry(ies) across {len(by_send)} send group(s)"
    if bad:
        detail += "; new id on retry: " + ", ".join(bad)
    return Check(CHECK_NAMES[6], not bad, detail)


def log_paths(data_dir: Path) -> list[Path]:
    paths = [data_dir / "activity.jsonl"]
    paths.extend(sorted(data_dir.glob("*.log")))
    return paths


def run_checks(data_dir: Path, since: date | None = None) -> list[Check]:
    events = load_events(data_dir / "activity.jsonl")
    pending = _pending_ids(data_dir)
    rules = load_json(data_dir / "rules.json").get("rules", [])
    if not isinstance(rules, list):
        rules = []
    settings = load_json(data_dir / "settings.json")
    secrets = _secret_values(data_dir / "secrets.json")
    return [
        check_one_order_per_rule(events, rules),
        check_settled(events, pending),
        check_state_when_sent(events),
        check_quote_age(events, since),
        check_max_order(events, settings),
        check_keys(log_paths(data_dir), secrets),
        check_retry_ids(events),
    ]


def render(checks: Iterable[Check], data_dir: Path) -> str:
    items = list(checks)
    failed = sum(1 for check in items if not check.ok)
    lines = [f"Paper-gate check: {data_dir}"]
    lines.extend(
        f"[{'PASS' if check.ok else 'FAIL'}] {check.name}: {check.detail}"
        for check in items
    )
    lines.append(
        f"Result: {'FAIL' if failed else 'PASS'} "
        f"({len(items) - failed}/{len(items)} checks)"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Paper-gate invariants")
    parser.add_argument("--data-dir", help="folder holding activity.jsonl")
    parser.add_argument(
        "--since", help="only check quote age for orders on or after YYYY-MM-DD"
    )
    args = parser.parse_args(argv)
    data_dir = find_data_dir(args.data_dir)
    if not data_dir.exists():
        print(f"data folder not found: {data_dir}")
        return 2
    since = date.fromisoformat(args.since) if args.since else None
    checks = run_checks(data_dir, since)
    print(render(checks, data_dir))
    return 0 if all(check.ok for check in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
