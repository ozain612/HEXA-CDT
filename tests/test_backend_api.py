import json

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app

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
