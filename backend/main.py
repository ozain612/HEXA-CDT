from __future__ import annotations

import argparse
import hmac
import json
import os
import queue
import socket
import threading
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from backend.core import (
    ActivityLog,
    BotState,
    BotStateStore,
    PLAN_CAPS,
    PLANS,
    RateLimiter,
    Settings,
    SettingsStore,
)
from backend.spike_server import ALLOWED_ORIGINS, Feed, alpaca_config, load_env, now_ms


class SettingsUpdate(BaseModel):
    plan: str | None = None
    request_cap: int | None = Field(default=None, ge=1, le=100000)
    max_order_size: Decimal | None = Field(default=None, gt=0)
    max_daily_loss_percent: Decimal | None = Field(default=None, gt=0, le=100)


class ResumeRequest(BaseModel):
    confirm: bool = False


def _write_sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event)}\n\n"


def create_app(
    *,
    token: str,
    port: int,
    data_dir: Path,
    env_file: str | None = None,
    feed: Feed | None = None,
) -> FastAPI:
    load_env(env_file)
    data_dir = Path(data_dir)
    settings_store = SettingsStore(data_dir / "settings.json")
    settings = settings_store.load()
    if not settings_store.path.exists():
        settings_store.save(settings)
    state_store = BotStateStore(data_dir / "state.json", settings)
    activity = ActivityLog(data_dir / "activity.jsonl")
    limiter = RateLimiter(settings.request_cap)

    app = FastAPI(title="TDPRT backend", docs_url=None, redoc_url=None)
    app.state.token = token
    app.state.port = port
    app.state.data_dir = data_dir
    app.state.settings_store = settings_store
    app.state.settings = settings
    app.state.state_store = state_store
    app.state.activity = activity
    app.state.limiter = limiter
    app.state.feed = feed
    app.state.feed_lock = threading.Lock()

    def get_feed() -> Feed:
        with app.state.feed_lock:
            if app.state.feed is None:
                app.state.feed = Feed(feed=app.state.settings.public()["feed"])
            return app.state.feed

    account_cache: dict[str, Any] = {"at": 0.0, "value": None}

    def account_status() -> dict[str, Any]:
        config = alpaca_config()
        connected = config["has_key"] and config["has_secret"]
        if not connected:
            return {
                "mode": app.state.settings.trading_mode,
                "cash": None,
                "equity": None,
                "connected": False,
                "detail": "no paper key saved",
            }

        now = time.monotonic()
        if account_cache["value"] is not None and now - account_cache["at"] < 5:
            return account_cache["value"]

        try:
            from alpaca.trading.client import TradingClient

            client = TradingClient(
                os.environ["ALPACA_API_KEY"],
                os.environ["ALPACA_API_SECRET"],
                paper=config["paper"],
            )
            account = client.get_account()
            cash = float(account.cash)
            equity = float(account.equity)
            before = app.state.state_store.state
            app.state.state_store.record_equity(equity, str(account.account_number))
            if before != BotState.HALTED and app.state.state_store.state == BotState.HALTED:
                activity.append("safety", "daily loss limit hit", {"equity": equity})
            result = {
                "mode": app.state.settings.trading_mode,
                "cash": cash,
                "equity": equity,
                "connected": True,
                "detail": "paper account" if config["paper"] else "live account",
            }
        except Exception as error:
            result = {
                "mode": app.state.settings.trading_mode,
                "cash": None,
                "equity": None,
                "connected": True,
                "detail": f"account unavailable: {type(error).__name__}",
            }

        account_cache["at"] = now
        account_cache["value"] = result
        return result

    def state_payload() -> dict[str, Any]:
        account = account_status()
        return {
            "bot": app.state.state_store.snapshot(),
            "settings": app.state.settings.public(),
            "usage": app.state.limiter.usage(),
            "account": account,
        }

    @app.middleware("http")
    async def local_guard(request: Request, call_next):
        allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if request.headers.get("host", "") not in allowed_hosts:
            return JSONResponse({"error": "bad host"}, status_code=403)

        origin = request.headers.get("origin")
        if origin is not None and origin not in ALLOWED_ORIGINS:
            return JSONResponse({"error": "bad origin"}, status_code=403)

        if request.method == "OPTIONS":
            response = Response(status_code=204)
        else:
            provided = request.headers.get("x-tdprt-token", "")
            if not hmac.compare_digest(provided, token):
                return JSONResponse({"error": "missing or invalid token"}, status_code=401)
            response = await call_next(request)

        if origin in ALLOWED_ORIGINS:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"
        if request.method == "OPTIONS":
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "X-TDPRT-Token, Content-Type"
            response.headers["Access-Control-Max-Age"] = "600"
        return response

    @app.get("/health")
    @app.get("/api/health")
    def health():
        return {"ok": True, "service": "tdprt-backend"}

    @app.get("/api/state")
    def get_state():
        return state_payload()

    @app.get("/api/settings")
    def get_settings():
        return app.state.settings.public()

    @app.put("/api/settings")
    def update_settings(update: SettingsUpdate):
        changes = update.model_dump(exclude_unset=True)
        if "plan" in changes and changes["plan"] not in PLANS:
            return JSONResponse({"error": "unknown plan"}, status_code=422)

        old = app.state.settings
        plan = changes.get("plan", old.plan)
        request_cap = changes.get("request_cap")
        if request_cap is None and plan != old.plan and plan in PLAN_CAPS:
            request_cap = PLAN_CAPS[plan]

        new = Settings(
            plan=plan,
            request_cap=request_cap if request_cap is not None else old.request_cap,
            max_order_size=changes.get("max_order_size", old.max_order_size),
            max_daily_loss_percent=changes.get(
                "max_daily_loss_percent", old.max_daily_loss_percent
            ),
            trading_mode=old.trading_mode,
        )
        app.state.settings_store.save(new)
        app.state.settings = new
        app.state.state_store.settings = new
        app.state.limiter.set_cap(new.request_cap)
        activity.append("settings", "settings changed", {"before": old.public(), "after": new.public()})
        return new.public()

    @app.get("/api/activity")
    def get_activity(limit: int = Query(default=50, ge=1, le=500)):
        return {"items": activity.read(limit)}

    @app.post("/api/control/pause")
    def pause_bot():
        before = app.state.state_store.state.value
        after = app.state.state_store.pause().value
        activity.append("safety", "bot paused", {"from": before, "to": after})
        return state_payload()

    @app.post("/api/control/resume")
    def resume_bot(payload: ResumeRequest | None = None):
        confirm = payload.confirm if payload else False
        try:
            app.state.state_store.resume(confirm=confirm)
        except ValueError as error:
            activity.append("safety", "resume refused", {"reason": str(error)})
            return JSONResponse({"error": str(error)}, status_code=409)
        activity.append("safety", "bot resumed")
        return state_payload()

    @app.post("/api/control/kill")
    def kill_bot():
        after = app.state.state_store.halt("kill switch")
        activity.append("safety", "kill switch", {"to": after.value})
        return state_payload()

    @app.get("/spike/config")
    def spike_config():
        config = alpaca_config()
        return {
            "has_key": config["has_key"],
            "has_secret": config["has_secret"],
            "paper": config["paper"],
            "symbol": config["symbol"],
            "feed": app.state.settings.public()["feed"],
        }

    @app.get("/spike/stream")
    def spike_stream():
        live_feed = get_feed()
        source = live_feed.subscribe()

        def events():
            try:
                yield _write_sse({"type": "status", **live_feed.status, "sent_ms": now_ms()})
                while True:
                    try:
                        event = source.get(timeout=15)
                    except queue.Empty:
                        event = {"type": "ping", "sent_ms": now_ms()}
                    yield _write_sse(event)
            finally:
                live_feed.unsubscribe(source)

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "Connection": "close"},
        )

    return app


def default_data_dir(env_file: str | None = None) -> Path:
    explicit = os.environ.get("TDPRT_DATA_DIR")
    if explicit:
        return Path(explicit)
    if env_file:
        return Path(env_file).resolve().parent / "TDPRT-data"
    candidates = [Path.cwd() / "TDPRT-data", Path(__file__).resolve().parent.parent / "TDPRT-data"]
    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            return candidate
        except OSError:
            continue
    return Path.home() / ".tdprt"


def main() -> None:
    parser = argparse.ArgumentParser(description="TDPRT local backend")
    parser.add_argument("--token", required=True, help="per-start local API token")
    parser.add_argument("--port", type=int, default=0, help="loopback port; 0 picks a free one")
    parser.add_argument("--data-dir", help="settings, state and activity directory")
    parser.add_argument("--env-file", help="optional .env file")
    args = parser.parse_args()

    load_env(args.env_file)
    data_dir = Path(args.data_dir) if args.data_dir else default_data_dir(args.env_file)

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", args.port))
    port = sock.getsockname()[1]
    app = create_app(token=args.token, port=port, data_dir=data_dir, env_file=args.env_file)

    print(f"PORT={port}", flush=True)
    config = uvicorn.Config(app, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    try:
        server.run(sockets=[sock])
    finally:
        sock.close()


if __name__ == "__main__":
    main()
