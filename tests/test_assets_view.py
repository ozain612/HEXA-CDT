import pytest

from backend.assets_view import asset_row


def test_asset_row_uses_live_price_for_a_held_position():
    row = asset_row(
        {"symbol": "NVDA", "asset_class": "stock"},
        {"price": 130.0, "age_seconds": 1.0, "stale": False, "source": "stream"},
        {"price": 129.5, "trade_time_ms": 0, "prev_close": 128.0},
        {"qty": 2.0, "avg_entry_price": 100.0},
        now_ms=10_000,
    )

    assert row["price"] == 130.0
    assert row["source"] == "stream"
    assert row["market_value"] == 260.0
    assert row["unrealized_pl"] == 60.0
    assert row["change_today"] == 2.0
    assert row["change_pct"] == pytest.approx(1.5625)
    assert row["stale"] is False


def test_asset_row_falls_back_to_a_delayed_snapshot():
    row = asset_row(
        {"symbol": "NVDA", "asset_class": "stock"},
        None,
        {"price": 129.5, "trade_time_ms": 100_000, "prev_close": 128.0},
        None,
        now_ms=130_000,
    )

    assert row["price"] == 129.5
    assert row["source"] == "delayed"
    assert row["age_seconds"] == 30.0
    assert row["quantity"] == 0.0
    assert row["market_value"] == 0.0
    assert row["change_today"] == 1.5
    assert row["stale"] is False


def test_asset_row_without_a_price_is_stale():
    row = asset_row({"symbol": "NVDA"}, None, None, None, now_ms=1)

    assert row["price"] is None
    assert row["age_seconds"] is None
    assert row["quantity"] == 0.0
    assert row["stale"] is True
