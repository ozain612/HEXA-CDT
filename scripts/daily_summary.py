"""Daily counts from the Activity log. Prints numbers only, never event data."""

from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from datetime import date, datetime
from pathlib import Path

METRICS = [
    "orders sent",
    "orders filled",
    "rejections",
    "stale-data stops",
    "reconnects",
    "406 banners",
    "halts",
    "restarts",
]


def summarize(entries: list[dict], day: date) -> Counter:
    counts: Counter = Counter()
    starts = 0
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        try:
            at = datetime.fromisoformat(str(entry.get("time", ""))).astimezone()
        except ValueError:
            continue
        if at.date() != day:
            continue
        kind = entry.get("kind")
        message = entry.get("message")
        if message == "order sent":
            counts["orders sent"] += 1
        elif message == "order filled":
            counts["orders filled"] += 1
        elif message == "order rejected":
            counts["rejections"] += 1
        elif kind == "waiting" and message == "waiting for data":
            counts["stale-data stops"] += 1
        elif message == "market reconnect":
            counts["reconnects"] += 1
        elif message == "stream refused (406)":
            counts["406 banners"] += 1
        elif message in {"kill switch", "daily loss limit hit"}:
            counts["halts"] += 1
        elif message == "bot started":
            starts += 1
    counts["restarts"] = max(0, starts - 1)
    counts["bot starts"] = starts
    return counts


def render(counts: Counter, day: date) -> str:
    lines = [f"Activity summary for {day.isoformat()} (local)"]
    lines.extend(f"{name}: {counts.get(name, 0)}" for name in METRICS)
    lines.append(f"bot starts: {counts.get('bot starts', 0)}")
    return "\n".join(lines)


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


def load(path: Path) -> list[dict]:
    if not path.exists():
        return []
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue
    return entries


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Counts from the Activity log by day")
    parser.add_argument("--data-dir", help="folder holding activity.jsonl")
    parser.add_argument("--date", help="local day as YYYY-MM-DD (default: today)")
    args = parser.parse_args(argv)
    day = date.fromisoformat(args.date) if args.date else date.today()
    counts = summarize(load(find_data_dir(args.data_dir) / "activity.jsonl"), day)
    print(render(counts, day))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
