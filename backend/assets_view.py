"""One Assets-tab row from a live quote, an Alpaca snapshot and a held position."""

from __future__ import annotations

from typing import Any

from backend.market_data import STALE_SECONDS


def asset_row(
    asset: dict[str, str],
    quote: dict[str, Any] | None,
    snapshot: dict[str, Any] | None,
    position: dict[str, Any] | None,
    now_ms: int,
) -> dict[str, Any]:
    price = quote.get("price") if quote else None
    age = quote.get("age_seconds") if quote else None
    source = quote.get("source") if quote else None
    snapshot = snapshot or {}
    if price is None and snapshot.get("price") is not None:
        price = snapshot["price"]
        source = "delayed"
        trade_ms = snapshot.get("trade_time_ms")
        age = max(0.0, now_ms / 1000 - trade_ms / 1000) if trade_ms else None

    prev_close = snapshot.get("prev_close")
    held = position or {"qty": 0.0}
    qty = held.get("qty")
    avg = held.get("avg_entry_price")

    market_value = price * qty if price is not None and qty is not None else None
    unrealized_pl = (
        (price - avg) * qty
        if price is not None and avg is not None and qty is not None
        else None
    )
    change = price - prev_close if price is not None and prev_close else None
    change_pct = change / prev_close * 100 if change is not None else None

    if quote is not None and quote.get("price") is not None:
        stale = bool(quote.get("stale"))
    else:
        stale = age is None or age > STALE_SECONDS

    return {
        "symbol": asset["symbol"],
        "asset_class": asset.get("asset_class", "stock"),
        "price": price,
        "age_seconds": round(age, 3) if age is not None else None,
        "source": source,
        "stale": stale,
        "quantity": qty,
        "avg_entry_price": avg,
        "market_value": market_value,
        "unrealized_pl": unrealized_pl,
        "change_today": change,
        "change_pct": change_pct,
    }
