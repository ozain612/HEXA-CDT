import json
from datetime import UTC
from decimal import Decimal
from pathlib import Path

from backend.core import (
    ActivityLog,
    BotState,
    BotStateStore,
    RateLimiter,
    SafetyLimits,
    Settings,
    SettingsStore,
    evaluate_order,
)


def test_max_order_size_blocks_buys_only():
    limits = SafetyLimits(max_order_size=Decimal("500"), max_daily_loss_percent=Decimal("2"))

    allowed, reason = evaluate_order("buy", Decimal("500"), limits)
    assert allowed is True
    assert reason is None

    allowed, reason = evaluate_order("buy", Decimal("500.01"), limits)
    assert allowed is False
    assert reason == "above the maximum order size"

    allowed, reason = evaluate_order("sell", Decimal("50000"), limits)
    assert allowed is True
    assert reason is None


def test_daily_loss_limit_halts_when_equity_falls_below_the_floor(tmp_path: Path):
    limits = SafetyLimits(max_order_size=Decimal("500"), max_daily_loss_percent=Decimal("2"))
    assert limits.daily_loss_exceeded(Decimal("1000"), Decimal("980")) is False
    assert limits.daily_loss_exceeded(Decimal("1000"), Decimal("979.99")) is True


def test_equity_record_halts_and_survives_restart(tmp_path: Path):
    from datetime import datetime

    fixed = datetime(2026, 1, 2, 15, 0, tzinfo=UTC)
    store = BotStateStore(tmp_path / "state.json", Settings(), clock=lambda: fixed)
    store.resume()
    store.record_equity(Decimal("1000"), "acct-1")
    assert store.state == BotState.RUNNING

    store.record_equity(Decimal("979"))
    assert store.state == BotState.HALTED
    assert store.halt_reason == "daily loss limit"

    restarted = BotStateStore(
        tmp_path / "state.json", Settings(), clock=lambda: fixed
    )
    assert restarted.state == BotState.HALTED


def test_first_run_starts_paused_and_survives_restart(tmp_path: Path):
    settings = Settings()
    store = BotStateStore(tmp_path / "state.json", settings)
    assert store.state == BotState.PAUSED

    store.resume()
    assert store.state == BotState.RUNNING

    restarted = BotStateStore(tmp_path / "state.json", settings)
    assert restarted.state == BotState.RUNNING


def test_halted_survives_restart_and_needs_confirmation_to_resume(tmp_path: Path):
    store = BotStateStore(tmp_path / "state.json", Settings())
    store.resume()
    store.halt("kill switch")

    restarted = BotStateStore(tmp_path / "state.json", Settings())
    assert restarted.state == BotState.HALTED
    assert restarted.halt_reason == "kill switch"

    try:
        restarted.resume()
    except ValueError as error:
        assert "confirmation" in str(error)
    else:
        raise AssertionError("halted state resumed without confirmation")

    restarted.resume(confirm=True)
    assert restarted.state == BotState.RUNNING
    assert restarted.halt_reason is None


def test_live_mode_starts_paused(tmp_path: Path):
    store = BotStateStore(tmp_path / "state.json", Settings(trading_mode="live"))
    assert store.state == BotState.PAUSED


def test_live_mode_keeps_halted_state(tmp_path: Path):
    path = tmp_path / "state.json"
    store = BotStateStore(path, Settings())
    store.halt("kill switch")

    live = BotStateStore(path, Settings(trading_mode="live"))
    assert live.state == BotState.HALTED
    assert live.halt_reason == "kill switch"


def test_rate_limiter_reserves_half_the_budget_for_the_bot():
    now = [0.0]
    limiter = RateLimiter(cap=10, clock=lambda: now[0])

    for _ in range(5):
        assert limiter.acquire("research") is True
    assert limiter.acquire("research") is False

    for _ in range(4):
        assert limiter.acquire("bot") is True
    assert limiter.acquire("bot") is False

    usage = limiter.usage()
    assert usage["calls"] == 9
    assert usage["effective_cap"] == 9
    assert usage["cap"] == 10

    now[0] = 61.0
    assert limiter.acquire("research") is True


def test_activity_log_is_append_only_and_redacts_secrets(tmp_path: Path):
    path = tmp_path / "activity.jsonl"
    log = ActivityLog(path)
    log.append(
        "settings",
        "keys changed",
        {
            "api_key": "secret-value",
            "alpaca_secret": "another-secret",
            "X-TDPRT-Token": "local-token",
            "message": "safe",
        },
    )
    log.append("safety", "paused", {"from": "running", "to": "paused"})

    text = path.read_text(encoding="utf-8")
    assert "secret-value" not in text
    assert "another-secret" not in text
    assert "local-token" not in text

    items = log.read(limit=1)
    assert len(items) == 1
    assert items[0]["message"] == "paused"
    assert log.read(limit=10)[0]["message"] == "keys changed"
    assert log.read(limit=10)[1]["message"] == "paused"
    assert json.loads(text.splitlines()[0])["data"]["api_key"] == "[redacted]"


def test_new_install_defaults_to_basic_plan(tmp_path: Path, monkeypatch):
    for name in (
        "TDPRT_PLAN",
        "TDPRT_REQUEST_CAP",
        "TDPRT_MAX_ORDER_SIZE",
        "TDPRT_MAX_DAILY_LOSS_PERCENT",
        "TDPRT_TRADING_MODE",
    ):
        monkeypatch.setenv(name, "")

    settings = SettingsStore(tmp_path / "settings.json").load()

    assert settings.plan == "basic"
    assert settings.request_cap == 200
    assert settings.public()["feed"] == "iex"
    assert settings.public()["stream_symbol_limit"] == 30


def test_settings_env_overrides_the_file(tmp_path: Path, monkeypatch):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"plan": "basic", "request_cap": 200}), encoding="utf-8")
    monkeypatch.setenv("TDPRT_PLAN", "algo_trader_plus")
    monkeypatch.setenv("TDPRT_REQUEST_CAP", "9000")

    settings = SettingsStore(path).load()

    assert settings.plan == "algo_trader_plus"
    assert settings.request_cap == 9000


def test_bad_settings_file_falls_back_to_safe_defaults(tmp_path: Path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"max_order_size": "not-a-number"}), encoding="utf-8")

    settings = SettingsStore(path).load()

    assert settings.max_order_size == Decimal("500")
    assert settings.max_daily_loss_percent == Decimal("2")
