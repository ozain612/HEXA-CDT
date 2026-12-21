import json
import os
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.connections import AlpacaKeys, AlpacaKeyStore
from backend.main import create_app, default_data_dir
from backend.rules import Rule

TOKEN = "test-token"
PORT = 54321


@pytest.fixture
def client(tmp_path, monkeypatch):
    for name in (
        "TDPRT_PLAN",
        "TDPRT_REQUEST_CAP",
        "TDPRT_MAX_ORDER_SIZE",
        "TDPRT_MAX_DAILY_LOSS_PERCENT",
        "TDPRT_TRADING_MODE",
        "ALPACA_API_KEY",
        "ALPACA_API_SECRET",
    ):
        monkeypatch.setenv(name, "")
    app = create_app(
        token=TOKEN,
        port=PORT,
        data_dir=tmp_path,
        env_file=str(tmp_path / "missing.env"),
    )
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as test_client:
        test_client.headers.update({"X-TDPRT-Token": TOKEN})
        yield test_client


@pytest.mark.skipif(os.name != "nt", reason="Windows app data path")
def test_default_data_dir_uses_desktop_app_folder(monkeypatch, tmp_path):
    monkeypatch.delenv("TDPRT_DATA_DIR", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path))

    assert default_data_dir() == tmp_path / "com.tdprt.desktop" / "TDPRT-data"


def test_guard_rejects_bad_host_origin_and_token(client):
    response = client.get("/health", headers={"Host": "evil.example"})
    assert response.status_code == 403

    response = client.get("/health", headers={"Origin": "http://evil.example"})
    assert response.status_code == 403

    response = client.get("/health", headers={"X-TDPRT-Token": "wrong"})
    assert response.status_code == 401

    response = client.get("/health", headers={"Origin": "http://tauri.localhost"})
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://tauri.localhost"


def test_new_install_saves_basic_plan_and_iex_stream(client, tmp_path):
    settings = client.get("/api/settings").json()
    assert settings["plan"] == "basic"
    assert settings["request_cap"] == 200
    assert settings["feed"] == "iex"
    assert settings["stream_symbol_limit"] == 30

    saved = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert saved["plan"] == "basic"
    assert saved["request_cap"] == 200

    config = client.get("/spike/config").json()
    assert config["feed"] == "iex"


def test_pause_resume_and_kill_need_manual_confirmation(client):
    assert client.get("/api/state").json()["bot"]["state"] == "paused"

    assert client.post("/api/control/resume").json()["bot"]["state"] == "running"
    assert client.post("/api/control/pause").json()["bot"]["state"] == "paused"
    assert client.post("/api/control/resume").json()["bot"]["state"] == "running"

    halted = client.post("/api/control/kill").json()
    assert halted["bot"]["state"] == "halted"
    assert halted["bot"]["halt_reason"] == "kill switch"

    response = client.post("/api/control/resume")
    assert response.status_code == 409
    assert "confirmation" in response.json()["error"]

    resumed = client.post("/api/control/resume", json={"confirm": True}).json()
    assert resumed["bot"]["state"] == "running"
    assert resumed["bot"]["halt_reason"] is None


def test_state_survives_restart(client, tmp_path, monkeypatch):
    client.post("/api/control/kill")
    client.close()

    restarted = create_app(
        token=TOKEN,
        port=PORT,
        data_dir=tmp_path,
        env_file=str(tmp_path / "missing.env"),
    )
    with TestClient(restarted, base_url=f"http://127.0.0.1:{PORT}") as second:
        second.headers.update({"X-TDPRT-Token": TOKEN})
        state = second.get("/api/state").json()["bot"]
        assert state["state"] == "halted"
        assert state["halt_reason"] == "kill switch"


def test_settings_update_is_saved_and_logged(client, tmp_path):
    response = client.put("/api/settings", json={"plan": "algo_trader_plus"})
    assert response.status_code == 200
    settings = response.json()
    assert settings["request_cap"] == 10000
    assert settings["feed"] == "all"

    response = client.put("/api/settings", json={"max_order_size": "250.50"})
    assert response.status_code == 200
    assert response.json()["max_order_size"] == "250.50"

    saved = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert saved["plan"] == "algo_trader_plus"
    assert saved["max_order_size"] == "250.50"

    activity = client.get("/api/activity").json()["items"]
    assert any(item["message"] == "settings changed" for item in activity)
    assert TOKEN not in (tmp_path / "activity.jsonl").read_text(encoding="utf-8")

    response = client.put("/api/settings", json={"plan": "not-a-plan"})
    assert response.status_code == 422


def _mock_provider(client, rule):
    client.app.state.ai_caller = (
        lambda messages, response_format: json.dumps({"status": "ok", "rule": rule})
    )
    response = client.post(
        "/api/ai/providers",
        json={
            "name": "Mock",
            "base_url": "https://example.com/v1",
            "api_key": "secret-key",
            "model": "mock",
        },
    )
    assert response.status_code == 200
    response = client.post("/api/assets", json={"symbol": "NVDA"})
    assert response.status_code == 200


def _nvda_rule(symbol="NVDA", notional=100):
    return {
        "type": "trigger",
        "symbol": symbol,
        "asset_class": "stock",
        "mode": "once",
        "condition": {
            "compare": "current_price",
            "against": "avg_price_window",
            "window_minutes": 5,
            "min_increase_pct": 1,
        },
        "action": {"side": "buy", "notional_usd": notional},
    }


def test_parse_confirm_and_raw_round_trip(client, tmp_path):
    _mock_provider(client, _nvda_rule())
    response = client.post(
        "/api/parse",
        json={"text": "Buy $100 of NVDA when it is 1% above its 5-minute average."},
    )
    assert response.status_code == 200
    parsed = response.json()
    assert parsed["status"] == "ok"
    assert parsed["rule"]["id"] == "r_0001"
    assert parsed["rule"]["parsed_by"] == "Mock:mock"

    assert client.get("/api/rules").json()["rules"] == []

    saved = client.post("/api/rules/confirm", json={"rule": parsed["rule"]})
    assert saved.status_code == 200
    assert saved.json()["rules"][0]["id"] == "r_0001"

    raw = client.get("/api/rules/raw").json()["text"]
    assert "r_0001" in raw
    assert "Buy $100 of NVDA" in raw

    broken = client.put("/api/rules/raw", json={"text": '{"rules": [{"symbol": "NVDA"}]}'})
    assert broken.status_code == 422
    assert "r_0001" in client.get("/api/rules/raw").json()["text"]

    activity = (tmp_path / "activity.jsonl").read_text(encoding="utf-8")
    assert "secret-key" not in activity


def test_schedule_parse_and_confirm_keeps_count_and_total(client):
    _mock_provider(
        client,
        {
            "type": "schedule",
            "symbol": "NVDA",
            "asset_class": "stock",
            "mode": "once",
            "schedule": {"interval_minutes": 1, "buy_count": 5},
            "action": {"side": "buy", "notional_usd": 1},
        },
    )

    parsed = client.post(
        "/api/parse",
        json={"text": "Buy $1 of NVDA every minute for the next 5 minutes."},
    ).json()
    assert parsed["status"] == "ok"
    assert parsed["line"] == "5 buys of $1 in NVDA, one per minute, total $5"

    saved = client.post("/api/rules/confirm", json={"rule": parsed["rule"]}).json()
    rule = saved["rules"][0]
    assert rule["schedule"]["buy_count"] == 5
    assert rule["schedule"]["buys_done"] == 0
    assert rule["schedule"]["skipped"] == 0
    assert rule["schedule"]["next_at"]
    assert rule["schedule"]["expires_at"]


def test_share_parse_line_uses_the_current_price(client):
    _mock_provider(
        client,
        {
            "type": "trigger",
            "symbol": "NVDA",
            "asset_class": "stock",
            "mode": "once",
            "condition": {
                "compare": "current_price",
                "against": "avg_price_window",
                "window_minutes": 5,
                "min_increase_pct": 1,
            },
            "action": {"side": "buy", "quantity_shares": 1},
        },
    )
    client.app.state.market = SimpleNamespace(
        quote=lambda symbol: {"price": 130.0}
    )

    parsed = client.post(
        "/api/parse",
        json={
            "text": (
                "Buy 1 NVIDIA stock if the price is 1% above the 5 minute average."
            )
        },
    ).json()

    assert parsed["status"] == "ok"
    assert parsed["line"] == (
        "1 share of NVDA, about $130, when price is 1% above its 5-minute "
        "average, once."
    )


def test_parse_says_estimate_and_max_check_are_unavailable_without_a_price(client):
    client.put("/api/settings", json={"max_order_size": "500"})
    _mock_provider(
        client,
        {
            "type": "trigger",
            "symbol": "NVDA",
            "asset_class": "stock",
            "mode": "once",
            "condition": {
                "compare": "current_price",
                "against": "avg_price_window",
                "window_minutes": 5,
                "min_increase_pct": 1,
            },
            "action": {"side": "buy", "quantity_shares": 2},
        },
    )

    parsed = client.post(
        "/api/parse",
        json={
            "text": (
                "Buy 2 shares of NVDA if the price is 1% above the 5 minute average."
            )
        },
    ).json()

    assert parsed["status"] == "ok"
    assert "estimate unavailable" in parsed["line"]
    assert "not checked" in parsed["warning"]
    assert "estimate unavailable" in parsed["warning"]


def test_parse_share_max_warning_says_it_used_an_estimate(client):
    client.put("/api/settings", json={"max_order_size": "500"})
    _mock_provider(
        client,
        {
            "type": "trigger",
            "symbol": "NVDA",
            "asset_class": "stock",
            "mode": "once",
            "condition": {
                "compare": "current_price",
                "against": "avg_price_window",
                "window_minutes": 5,
                "min_increase_pct": 1,
            },
            "action": {"side": "buy", "quantity_shares": 2},
        },
    )
    client.app.state.market = SimpleNamespace(
        quote=lambda symbol: {"price": 400.0}
    )

    parsed = client.post(
        "/api/parse",
        json={
            "text": (
                "Buy 2 shares of NVDA if the price is 1% above the 5 minute average."
            )
        },
    ).json()

    assert parsed["status"] == "ok"
    assert "maximum order size" in parsed["warning"]
    assert "estimated price" in parsed["warning"]


def test_parse_warns_when_a_buy_is_above_the_maximum_order_size(client):
    client.put("/api/settings", json={"max_order_size": "500"})
    _mock_provider(
        client,
        {
            "type": "trigger",
            "symbol": "NVDA",
            "asset_class": "stock",
            "mode": "once",
            "condition": {
                "compare": "current_price",
                "against": "avg_price_window",
                "window_minutes": 5,
                "min_increase_pct": 1,
            },
            "action": {"side": "buy", "notional_usd": 600},
        },
    )

    parsed = client.post(
        "/api/parse",
        json={
            "text": "Buy $600 of NVDA if the price is 1% above the 5 minute average"
        },
    ).json()

    assert parsed["status"] == "ok"
    assert "maximum order size" in parsed["warning"]
    assert "$500" in parsed["warning"]


def test_parse_rejects_missing_amount_and_asset_outside_box(client):
    _mock_provider(client, _nvda_rule(symbol="TSLA"))

    missing = client.post(
        "/api/parse",
        json={"text": "Buy NVDA when it is 1% above its 5-minute average."},
    ).json()
    assert missing["status"] == "needs_clarification"
    assert "amount" in missing["question"]

    outside = client.post(
        "/api/parse",
        json={"text": "Buy $100 of TSLA when it is 1% above its 5-minute average."},
    ).json()
    assert outside["status"] == "error"
    assert "asset box" in outside["message"]
    assert client.get("/api/rules").json()["rules"] == []


def test_ai_provider_key_is_masked(client):
    _mock_provider(client, _nvda_rule())
    data = client.get("/api/ai/providers").json()
    assert data["providers"][0]["key_preview"] == "saved"
    assert "secret-key" not in json.dumps(data)
    assert "api_key" not in data["providers"][0]


def test_alpaca_keys_are_masked_and_only_change_when_paused(client, tmp_path):
    response = client.post(
        "/api/connections/alpaca",
        json={"key_id": "PKTEST", "secret": "SECRET", "paper": True},
    )
    assert response.status_code == 200
    assert response.json()["key_set"] is True
    assert "SECRET" not in json.dumps(client.get("/api/connections/alpaca").json())

    client.post("/api/control/resume")
    blocked = client.post(
        "/api/connections/alpaca",
        json={"key_id": "PK2", "secret": "S2", "paper": True},
    )
    assert blocked.status_code == 409

    saved = json.loads((tmp_path / "secrets.json").read_text(encoding="utf-8"))
    assert saved["key_id"] == "PKTEST"


def test_live_mode_guards(client):
    assert client.post("/api/trading-mode", json={"mode": "live"}).status_code == 409

    client.post(
        "/api/connections/alpaca",
        json={"key_id": "LIVE", "secret": "SECRET", "paper": False},
    )
    assert client.post("/api/trading-mode", json={"mode": "live"}).status_code == 409

    client.put("/api/settings", json={"max_order_size": "400"})
    response = client.post(
        "/api/trading-mode", json={"mode": "live", "typed": "live"}
    )
    assert response.status_code == 409
    assert client.get("/api/settings").json()["trading_mode"] == "paper"


def test_parser_tests_endpoint_runs_small_set(client):
    _mock_provider(client, _nvda_rule())
    data = client.post("/api/ai/providers/p_0001/parser-tests").json()
    assert data["total"] == 5
    assert data["passed"] == 5


def test_account_poll_failure_marks_data_unfresh_and_recovers(tmp_path, monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "key")
    monkeypatch.setenv("ALPACA_API_SECRET", "secret")
    monkeypatch.setattr("backend.main.ACCOUNT_CACHE_SECONDS", 0)
    broken = {"value": True}

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        def get_account(self):
            if broken["value"]:
                raise ConnectionError("alpaca is down")
            return SimpleNamespace(cash="1000", equity="1000", account_number="A")

    monkeypatch.setattr("alpaca.trading.client.TradingClient", Client)

    app = create_app(
        token=TOKEN,
        port=PORT,
        data_dir=tmp_path,
        env_file=str(tmp_path / "missing.env"),
    )
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as client:
        client.headers.update({"X-TDPRT-Token": TOKEN})
        client.post("/api/control/resume")
        failed = client.get("/api/state").json()

        broken["value"] = False
        recovered = client.get("/api/state").json()

    assert failed["account"]["fresh"] is False
    assert failed["account"]["equity"] is None
    assert failed["account"]["detail"].startswith("account unavailable")
    assert failed["bot"]["state"] == "running"

    assert recovered["account"]["fresh"] is True
    assert recovered["account"]["equity"] == 1000.0
    assert recovered["account"]["age_seconds"] == 0.0
    assert recovered["bot"]["state"] == "running"


def test_account_data_older_than_the_bound_is_not_fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "key")
    monkeypatch.setenv("ALPACA_API_SECRET", "secret")
    monkeypatch.setattr("backend.main.ACCOUNT_CACHE_SECONDS", 0)
    monkeypatch.setattr("backend.main.ACCOUNT_STALE_SECONDS", -1)

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        def get_account(self):
            return SimpleNamespace(cash="1000", equity="1000", account_number="A")

    monkeypatch.setattr("alpaca.trading.client.TradingClient", Client)
    app = create_app(
        token=TOKEN,
        port=PORT,
        data_dir=tmp_path,
        env_file=str(tmp_path / "missing.env"),
    )
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as client:
        client.headers.update({"X-TDPRT-Token": TOKEN})
        account = client.get("/api/state").json()["account"]

    assert account["equity"] == 1000.0
    assert account["fresh"] is False


def test_saved_settings_key_wins_over_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "env-key")
    monkeypatch.setenv("ALPACA_API_SECRET", "env-secret")
    store = AlpacaKeyStore(tmp_path / "secrets.json")
    store.save(AlpacaKeys(key_id="saved-key", secret="saved-secret", paper=True))

    store.apply(store.load())

    assert os.environ["ALPACA_API_KEY"] == "saved-key"
    assert os.environ["ALPACA_API_SECRET"] == "saved-secret"
    assert store.source == "saved in Settings"
    assert store.conflict is True


def test_env_key_is_used_when_settings_is_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "env-key")
    monkeypatch.setenv("ALPACA_API_SECRET", "env-secret")
    store = AlpacaKeyStore(tmp_path / "secrets.json")

    store.apply(store.load())

    assert os.environ["ALPACA_API_KEY"] == "env-key"
    assert os.environ["ALPACA_API_SECRET"] == "env-secret"
    assert store.source == ".env file"
    assert store.conflict is False


def test_matching_keys_do_not_warn(tmp_path, monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "same-key")
    monkeypatch.setenv("ALPACA_API_SECRET", "same-secret")
    store = AlpacaKeyStore(tmp_path / "secrets.json")
    store.save(AlpacaKeys(key_id="same-key", secret="same-secret", paper=True))

    store.apply(store.load())

    assert store.source == "saved in Settings"
    assert store.conflict is False


def test_connection_reports_source_and_conflict(tmp_path, monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "env-key")
    monkeypatch.setenv("ALPACA_API_SECRET", "env-secret")
    (tmp_path / "secrets.json").write_text(
        json.dumps(
            {"key_id": "saved-key", "secret": "saved-secret", "paper": True}
        ),
        encoding="utf-8",
    )
    app = create_app(
        token=TOKEN,
        port=PORT,
        data_dir=tmp_path,
        env_file=str(tmp_path / "missing.env"),
    )
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as client:
        client.headers.update({"X-TDPRT-Token": TOKEN})
        data = client.get("/api/connections/alpaca").json()

    assert data["source"] == "saved in Settings"
    assert data["key_conflict"] is True
    assert "saved-secret" not in json.dumps(data)
    assert os.environ["ALPACA_API_KEY"] == "saved-key"


class FakeMarket:
    def __init__(self):
        self.started = False

    def start(self):
        self.started = True

    def status(self):
        return {
            "mode": "live",
            "detail": "streaming",
            "banner": None,
            "reconnects": 0,
            "gaps_filled": 0,
            "symbols": ["SPY"],
            "last_trade_age_seconds": 1.0,
        }

    def quote(self, symbol):
        return {
            "symbol": symbol.upper(),
            "price": 100.0,
            "age_seconds": 1.0,
            "stale": False,
            "source": "stream",
        }

    def symbol_bars(self, symbol):
        return [{"symbol": symbol.upper(), "close": 100.0}]


def test_market_endpoints_read_the_shared_stream(tmp_path):
    market = FakeMarket()
    app = create_app(
        token=TOKEN,
        port=PORT,
        data_dir=tmp_path,
        env_file=str(tmp_path / "missing.env"),
        market=market,
    )
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as client:
        client.headers.update({"X-TDPRT-Token": TOKEN})
        status = client.get("/api/market/status").json()
        quote = client.get("/api/market/quote/spy").json()
        bars = client.get("/api/market/bars/spy").json()

    assert market.started is True
    assert status["mode"] == "live"
    assert quote["price"] == 100.0
    assert quote["symbol"] == "SPY"
    assert bars["bars"][0]["close"] == 100.0


def test_asset_rows_follow_the_stream(tmp_path, monkeypatch):
    for name in ("ALPACA_API_KEY", "ALPACA_API_SECRET"):
        monkeypatch.delenv(name, raising=False)
    market = FakeMarket()
    app = create_app(
        token=TOKEN,
        port=PORT,
        data_dir=tmp_path,
        env_file=str(tmp_path / "missing.env"),
        market=market,
    )
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as client:
        client.headers.update({"X-TDPRT-Token": TOKEN})
        added = client.post("/api/assets", json={"symbol": "NVDA"})
        rows = client.get("/api/assets/rows").json()

    assert added.status_code == 200
    assert rows["rows"][0]["symbol"] == "NVDA"
    assert rows["rows"][0]["price"] == 100.0
    assert rows["rows"][0]["source"] == "stream"
    assert rows["rows"][0]["quantity"] == 0.0
    assert rows["market"]["mode"] == "live"


def test_add_asset_checks_the_tradable_list(tmp_path, monkeypatch):
    for name in ("ALPACA_API_KEY", "ALPACA_API_SECRET"):
        monkeypatch.delenv(name, raising=False)

    def refuse(symbol, asset_class):
        raise ValueError(f"{symbol} is not tradable")

    app = create_app(
        token=TOKEN,
        port=PORT,
        data_dir=tmp_path,
        env_file=str(tmp_path / "missing.env"),
        verify_asset=refuse,
    )
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as client:
        client.headers.update({"X-TDPRT-Token": TOKEN})
        response = client.post("/api/assets", json={"symbol": "ZZZZ"})
        assets = client.get("/api/assets").json()["assets"]

    assert response.status_code == 422
    assert "not tradable" in response.json()["error"]
    assert assets == []


def test_crypto_asset_is_rejected(tmp_path, monkeypatch):
    for name in ("ALPACA_API_KEY", "ALPACA_API_SECRET"):
        monkeypatch.delenv(name, raising=False)
    app = create_app(
        token=TOKEN,
        port=PORT,
        data_dir=tmp_path,
        env_file=str(tmp_path / "missing.env"),
    )
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as client:
        client.headers.update({"X-TDPRT-Token": TOKEN})
        response = client.post(
            "/api/assets", json={"symbol": "BTCUSD", "asset_class": "crypto"}
        )
        assets = client.get("/api/assets").json()["assets"]

    assert response.status_code == 422
    assert response.json()["error"] == "crypto is not supported yet"
    assert assets == []


def _failed_rule() -> dict:
    return Rule.from_json(
        {
            "id": "r_0001",
            "type": "trigger",
            "symbol": "NVDA",
            "condition": {
                "against": "avg_price_window",
                "window_minutes": 5,
                "min_increase_pct": 1,
            },
            "action": {"side": "buy", "notional_usd": 100},
            "status": "failed",
        }
    ).to_json()


def test_rearm_buy_while_held_asks_for_confirmation(tmp_path):
    (tmp_path / "rules.json").write_text(
        json.dumps({"rules": [_failed_rule()]}), encoding="utf-8"
    )
    app = create_app(
        token=TOKEN,
        port=PORT,
        data_dir=tmp_path,
        env_file=str(tmp_path / "missing.env"),
        positions=lambda: {"NVDA": {"qty": 1.0, "avg_entry_price": 100.0}},
    )
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as client:
        client.headers.update({"X-TDPRT-Token": TOKEN})
        refused = client.post("/api/rules/r_0001/rearm")
        after_refused = client.get("/api/rules").json()["rules"][0]["status"]
        confirmed = client.post("/api/rules/r_0001/rearm", json={"confirm": True})
        after_confirmed = client.get("/api/rules").json()["rules"][0]["status"]

    assert refused.status_code == 409
    assert refused.json()["needs_confirm"] is True
    assert after_refused == "failed"
    assert confirmed.status_code == 200
    assert after_confirmed == "active"


def _write_activity(tmp_path, items):
    (tmp_path / "activity.jsonl").write_text(
        "\n".join(json.dumps(item) for item in items) + "\n", encoding="utf-8"
    )


def test_activity_filters_and_export(client, tmp_path):
    _write_activity(
        tmp_path,
        [
            {
                "time": "t1",
                "kind": "orders",
                "message": "order filled",
                "data": {"rule_id": "r_0001", "symbol": "NVDA"},
            },
            {
                "time": "t2",
                "kind": "safety",
                "message": "bot paused",
                "data": {},
            },
            {
                "time": "t3",
                "kind": "waiting",
                "message": "not enough data",
                "data": {"rule_id": "r_0002", "symbol": "AAPL"},
            },
        ],
    )

    def times(query):
        return [item["time"] for item in client.get("/api/activity", params=query).json()["items"]]

    assert times({"kind": "orders"}) == ["t1"]
    assert times({"rule": "r_0002"}) == ["t3"]
    assert times({"symbol": "nvda"}) == ["t1"]
    assert times({"q": "not enough"}) == ["t3"]

    csv_response = client.get("/api/activity/export", params={"format": "csv", "kind": "orders"})
    assert csv_response.status_code == 200
    assert csv_response.headers["content-type"].startswith("text/csv")
    assert "order filled" in csv_response.text
    assert "bot paused" not in csv_response.text

    json_response = client.get("/api/activity/export", params={"format": "json"})
    assert [item["time"] for item in json_response.json()["items"]] == ["t1", "t2", "t3"]
    assert client.get("/api/activity/export", params={"format": "xml"}).status_code == 422
