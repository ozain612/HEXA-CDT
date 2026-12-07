from datetime import date, datetime, timedelta

from scripts.daily_summary import METRICS, render, summarize


def _entry(moment: datetime, kind: str, message: str, data=None) -> dict:
    return {
        "time": moment.isoformat(),
        "kind": kind,
        "message": message,
        "data": data or {},
    }


def test_counts_only_the_requested_day():
    now = datetime.now().astimezone()
    yesterday = (now - timedelta(days=1)).isoformat()
    entries = [
        _entry(now, "orders", "order sent"),
        _entry(now, "orders", "order filled"),
        _entry(now, "orders", "order rejected"),
        _entry(now, "waiting", "waiting for data"),
        _entry(now, "market", "market reconnect"),
        _entry(now, "market", "stream refused (406)"),
        _entry(now, "safety", "kill switch"),
        _entry(now, "safety", "daily loss limit hit"),
        _entry(now, "safety", "bot started"),
        _entry(now, "safety", "bot started"),
        {"time": yesterday, "kind": "orders", "message": "order sent"},
        {"time": "not a time", "kind": "orders", "message": "order sent"},
        "not a dict",
    ]

    counts = summarize(entries, now.date())

    assert counts["orders sent"] == 1
    assert counts["orders filled"] == 1
    assert counts["rejections"] == 1
    assert counts["stale-data stops"] == 1
    assert counts["reconnects"] == 1
    assert counts["406 banners"] == 1
    assert counts["halts"] == 2
    assert counts["restarts"] == 1
    assert counts["bot starts"] == 2


def test_empty_day_prints_zero_for_every_metric():
    day = date.today()
    text = render(summarize([], day), day)
    for name in METRICS:
        assert f"{name}: 0" in text


def test_render_does_not_print_event_data():
    now = datetime.now().astimezone()
    entries = [_entry(now, "orders", "order sent", {"api_secret": "sk-do-not-print"})]

    text = render(summarize(entries, now.date()), now.date())

    assert "orders sent: 1" in text
    assert "sk-do-not-print" not in text
