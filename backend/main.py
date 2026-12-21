from __future__ import annotations

import argparse
import csv
import hmac
import io
import json
import os
import queue
import socket
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from backend.ai import (
    PRESETS,
    AiError,
    Provider,
    ProviderStore,
    check_definition,
    check_provider,
    list_models,
)
from backend.assets_view import asset_row
from backend.connections import AlpacaKeys, AlpacaKeyStore
from backend.core import (
    PLAN_CAPS,
    PLANS,
    ActivityLog,
    BotState,
    BotStateStore,
    RateLimiter,
    Settings,
    SettingsStore,
)
from backend.market_data import MarketData
from backend.parser import RULE_SCHEMA, describe, parse_sentence
from backend.rules import Rule
from backend.rules_store import AssetStore, RuleStore
from backend.spike_server import ALLOWED_ORIGINS, Feed, alpaca_config, load_env, now_ms

ACCOUNT_STALE_SECONDS = 90
ACCOUNT_CACHE_SECONDS = 5


def _start_schedule(rule: dict[str, Any], now: datetime) -> dict[str, Any]:
    data = dict(rule)
    schedule = dict(data.get("schedule") or {})
    try:
        interval = int(schedule.get("interval_minutes", 0))
        count = int(schedule.get("buy_count", 0))
    except (TypeError, ValueError):
        return data
    schedule["buys_done"] = 0
    schedule["skipped"] = 0
    schedule["next_at"] = now.isoformat()
    schedule["expires_at"] = (now + timedelta(minutes=interval * count)).isoformat()
    data["schedule"] = schedule
    return data


class SettingsUpdate(BaseModel):
    plan: str | None = None
    request_cap: int | None = Field(default=None, ge=1, le=100000)
    max_order_size: Decimal | None = Field(default=None, gt=0)
    max_daily_loss_percent: Decimal | None = Field(default=None, gt=0, le=100)


class ResumeRequest(BaseModel):
    confirm: bool = False


class ReArmRequest(BaseModel):
    confirm: bool = False


class AlpacaKeyUpdate(BaseModel):
    key_id: str = ""
    secret: str = ""
    paper: bool = True


class TradingModeRequest(BaseModel):
    mode: str
    typed: str = ""
    account_id: str | None = None


class AssetUpdate(BaseModel):
    symbol: str
    asset_class: str = "stock"


class ParseRequest(BaseModel):
    text: str
    rule_id: str | None = None


class ConfirmRuleRequest(BaseModel):
    rule: dict[str, Any]
    source: str = "command"


class RawRulesRequest(BaseModel):
    text: str


class ProviderRequest(BaseModel):
    id: str | None = None
    name: str
    base_url: str
    api_key: str | None = None
    model: str | None = None
    preset: str | None = None
    definition: dict[str, Any] | None = None


class DefinitionTestRequest(BaseModel):
    definition: dict[str, Any]
    api_key: str = ""
    model: str = ""


def _write_sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event)}\n\n"


def _iso_to_ms(value: str) -> int:
    return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)


def _verify_asset_alpaca(symbol: str, asset_class: str) -> None:
    config = alpaca_config()
    if not (config["has_key"] and config["has_secret"]):
        return
    try:
        from alpaca.trading.client import TradingClient
        from alpaca.trading.enums import AssetStatus

        client = TradingClient(
            os.environ["ALPACA_API_KEY"],
            os.environ["ALPACA_API_SECRET"],
            paper=config["paper"],
        )
        asset = client.get_asset(symbol)
    except Exception as error:  # noqa: BLE001 - show a short reason in the UI
        raise ValueError(
            f"could not verify {symbol} with Alpaca ({type(error).__name__})"
        ) from error
    if not asset.tradable or asset.status != AssetStatus.ACTIVE:
        raise ValueError(f"{symbol} is not tradable on Alpaca right now")


def create_app(
    *,
    token: str,
    port: int,
    data_dir: Path,
    env_file: str | None = None,
    feed: Feed | None = None,
    market: MarketData | None = None,
    verify_asset: Callable[[str, str], None] | None = None,
    positions: Callable[[], dict[str, dict[str, float]]] | None = None,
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
    assets = AssetStore(data_dir / "assets.json")
    rules = RuleStore(data_dir / "rules.json")
    providers = ProviderStore(data_dir / "providers.json")
    alpaca_keys = AlpacaKeyStore(data_dir / "secrets.json")
    saved_alpaca = alpaca_keys.load()
    alpaca_keys.apply(saved_alpaca)

    app = FastAPI(title="TDPRT backend", docs_url=None, redoc_url=None)
    app.state.token = token
    app.state.port = port
    app.state.data_dir = data_dir
    app.state.settings_store = settings_store
    app.state.settings = settings
    app.state.state_store = state_store
    app.state.activity = activity
    app.state.limiter = limiter
    app.state.assets = assets
    app.state.rules = rules
    app.state.providers = providers
    app.state.alpaca_keys = alpaca_keys
    app.state.ai_caller = None
    app.state.feed = feed
    app.state.verify_asset = verify_asset or _verify_asset_alpaca
    app.state.market = market
    app.state.market_lock = threading.Lock()

    def selected_provider() -> Provider | None:
        providers_list, selected_id = providers.load()
        if not providers_list:
            return None
        for provider in providers_list:
            if provider.id == selected_id:
                return provider
        return providers_list[0]

    def market_symbols() -> list[str]:
        symbols = {item["symbol"] for item in assets.assets}
        symbols |= {
            str(rule["symbol"])
            for rule in rules.load()
            if rule.get("status") == "active"
        }
        return sorted(symbols)

    def get_market() -> MarketData:
        with app.state.market_lock:
            if app.state.market is None:
                app.state.market = MarketData(
                    market_symbols,
                    feed=app.state.settings.public()["feed"],
                    log=activity.append,
                )
            app.state.market.start()
            return app.state.market

    positions_cache: dict[str, Any] = {"at": 0.0, "value": {}}
    snapshot_cache: dict[str, Any] = {"at": 0.0, "key": (), "value": {}}

    def held_positions() -> dict[str, dict[str, float]]:
        if positions is not None:
            return positions()
        config = alpaca_config()
        if not (config["has_key"] and config["has_secret"]):
            return {}
        now = time.monotonic()
        if now - positions_cache["at"] < 5:
            return positions_cache["value"]
        result: dict[str, dict[str, float]] = {}
        try:
            from alpaca.trading.client import TradingClient

            client = TradingClient(
                os.environ["ALPACA_API_KEY"],
                os.environ["ALPACA_API_SECRET"],
                paper=config["paper"],
            )
            for item in client.get_all_positions():
                result[item.symbol] = {
                    "qty": float(item.qty),
                    "avg_entry_price": float(item.avg_entry_price),
                }
        except Exception:  # noqa: BLE001 - the rows fall back to no position
            result = {}
        positions_cache.update({"at": now, "value": result})
        return result

    def market_snapshots(symbols: list[str]) -> dict[str, dict[str, Any]]:
        config = alpaca_config()
        if not symbols or not (config["has_key"] and config["has_secret"]):
            return {}
        key = tuple(sorted({symbol.strip().upper() for symbol in symbols}))
        now = time.monotonic()
        if key == snapshot_cache["key"] and now - snapshot_cache["at"] < 30:
            return snapshot_cache["value"]
        request = urllib.request.Request(
            "https://data.alpaca.markets/v2/stocks/snapshots?symbols="
            + ",".join(key)
            + "&feed=iex",
            headers={
                "APCA-API-KEY-ID": os.environ["ALPACA_API_KEY"],
                "APCA-API-SECRET-KEY": os.environ["ALPACA_API_SECRET"],
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                data = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, ValueError, OSError):
            data = {}
        result: dict[str, dict[str, Any]] = {}
        if isinstance(data, dict):
            for symbol in key:
                item = data.get(symbol)
                if not isinstance(item, dict):
                    continue
                trade = item.get("latestTrade") or {}
                previous = item.get("prevDailyBar") or {}
                result[symbol] = {
                    "price": trade.get("p"),
                    "trade_time_ms": _iso_to_ms(trade["t"]) if trade.get("t") else None,
                    "prev_close": previous.get("c"),
                }
        snapshot_cache.update({"at": now, "key": key, "value": result})
        return result

    account_cache: dict[str, Any] = {
        "at": 0.0,
        "value": None,
        "ok": False,
        "last_ok": None,
    }

    def _with_freshness(value: dict[str, Any], now: float) -> dict[str, Any]:
        last_ok = account_cache["last_ok"]
        age = None if last_ok is None else now - last_ok
        result = dict(value)
        result["fresh"] = bool(
            account_cache["ok"] and age is not None and age <= ACCOUNT_STALE_SECONDS
        )
        result["age_seconds"] = None if age is None else round(age, 1)
        return result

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
                "fresh": False,
                "age_seconds": None,
            }

        now = time.monotonic()
        if (
            account_cache["value"] is not None
            and now - account_cache["at"] < ACCOUNT_CACHE_SECONDS
        ):
            return _with_freshness(account_cache["value"], now)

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
            account_cache["ok"] = True
            account_cache["last_ok"] = time.monotonic()
            result = {
                "mode": app.state.settings.trading_mode,
                "cash": cash,
                "equity": equity,
                "connected": True,
                "detail": "paper account" if config["paper"] else "live account",
            }
        except Exception as error:
            account_cache["ok"] = False
            result = {
                "mode": app.state.settings.trading_mode,
                "cash": None,
                "equity": None,
                "connected": True,
                "detail": f"account unavailable: {type(error).__name__}",
            }

        now = time.monotonic()
        result = _with_freshness(result, now)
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
            limits_saved=old.limits_saved
            or "max_order_size" in changes
            or "max_daily_loss_percent" in changes,
        )
        app.state.settings_store.save(new)
        app.state.settings = new
        app.state.state_store.settings = new
        app.state.limiter.set_cap(new.request_cap)
        activity.append("settings", "settings changed", {"before": old.public(), "after": new.public()})
        return new.public()

    def filtered_activity(
        kind: str | None, rule: str | None, symbol: str | None, text: str | None
    ) -> list[dict[str, Any]]:
        items = activity.read(10**9)

        def matches(item: dict[str, Any]) -> bool:
            data = item.get("data") or {}
            if kind and item.get("kind") != kind:
                return False
            if rule and data.get("rule_id") != rule:
                return False
            if symbol and str(data.get("symbol", "")).upper() != symbol.strip().upper():
                return False
            if text:
                blob = (
                    str(item.get("message", "")) + " " + json.dumps(data, default=str)
                ).lower()
                if text.lower() not in blob:
                    return False
            return True

        return [item for item in items if matches(item)]

    @app.get("/api/activity")
    def get_activity(
        limit: int = Query(default=50, ge=1, le=500),
        kind: str | None = None,
        rule: str | None = None,
        symbol: str | None = None,
        q: str | None = None,
    ):
        items = filtered_activity(kind, rule, symbol, q)
        return {"items": items[-limit:]}

    @app.get("/api/activity/export")
    def export_activity(
        format: str = "json",
        kind: str | None = None,
        rule: str | None = None,
        symbol: str | None = None,
        q: str | None = None,
    ):
        if format not in {"json", "csv"}:
            return JSONResponse({"error": "format must be json or csv"}, status_code=422)
        items = filtered_activity(kind, rule, symbol, q)
        if format == "csv":
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            writer.writerow(["time", "kind", "message", "data"])
            for item in items:
                writer.writerow(
                    [
                        item.get("time", ""),
                        item.get("kind", ""),
                        item.get("message", ""),
                        json.dumps(item.get("data") or {}, default=str),
                    ]
                )
            return Response(
                buffer.getvalue(),
                media_type="text/csv",
                headers={"Content-Disposition": 'attachment; filename="activity.csv"'},
            )
        return Response(
            json.dumps({"items": items}, indent=2, default=str),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="activity.json"'},
        )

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

    def rules_payload() -> dict[str, Any]:
        items = []
        for rule in rules.load():
            item = dict(rule)
            item["line"] = rule.get("text") or describe(rule)
            items.append(item)
        return {"rules": items}

    @app.get("/api/assets")
    def get_assets():
        return {"assets": assets.assets}

    @app.get("/api/assets/rows")
    def get_asset_rows():
        market = get_market()
        symbols = [item["symbol"] for item in assets.assets]
        positions = held_positions()
        snapshots = market_snapshots(symbols)
        now_ms = int(time.time() * 1000)
        rows = [
            asset_row(
                item,
                market.quote(item["symbol"]),
                snapshots.get(item["symbol"]),
                positions.get(item["symbol"]),
                now_ms,
            )
            for item in assets.assets
        ]
        status = market.status()
        return {
            "rows": rows,
            "market": {
                "mode": status["mode"],
                "detail": status["detail"],
                "banner": status["banner"],
            },
        }

    @app.post("/api/assets")
    def add_asset(update: AssetUpdate):
        try:
            symbol = assets.validate(update.symbol, update.asset_class)
            app.state.verify_asset(symbol, update.asset_class)
            result = assets.add(symbol, update.asset_class)
        except ValueError as error:
            return JSONResponse({"error": str(error)}, status_code=422)
        activity.append("assets", "asset added", {"symbol": symbol})
        return {"assets": result}

    @app.delete("/api/assets/{symbol}")
    def remove_asset(symbol: str):
        result = assets.remove(symbol)
        activity.append("assets", "asset removed", {"symbol": symbol.upper()})
        return {"assets": result}

    @app.get("/api/rules")
    def get_rules():
        return rules_payload()

    @app.get("/api/rules/raw")
    def get_rules_raw():
        return {"text": rules.raw()}

    @app.put("/api/rules/raw")
    def put_rules_raw(payload: RawRulesRequest):
        try:
            saved = rules.save_raw(payload.text)
        except ValueError as error:
            return JSONResponse({"error": str(error)}, status_code=422)
        activity.append("rules", "rules raw saved", {"count": len(saved)})
        return rules_payload()

    @app.delete("/api/rules/{rule_id}")
    def delete_rule(rule_id: str):
        try:
            rules.delete(rule_id)
        except ValueError as error:
            return JSONResponse({"error": str(error)}, status_code=404)
        activity.append("rules", "rule deleted", {"id": rule_id})
        return rules_payload()

    @app.post("/api/rules/{rule_id}/rearm")
    def rearm_rule(rule_id: str, payload: ReArmRequest | None = None):
        confirm = payload.confirm if payload else False
        for rule in rules.load():
            if rule["id"] != rule_id:
                continue
            side = str(rule.get("action", {}).get("side", ""))
            symbol = str(rule.get("symbol", "")).upper()
            position = held_positions().get(symbol)
            held = bool(position and float(position.get("qty", 0)) > 0)
            if side == "buy" and held and not confirm:
                return JSONResponse(
                    {
                        "error": f"{symbol} is still held; re-arming BUY buys more.",
                        "needs_confirm": True,
                    },
                    status_code=409,
                )
            data = dict(rule)
            data["status"] = "active"
            data.pop("executed_at", None)
            data.pop("order_id", None)
            if data.get("type") == "schedule":
                data = _start_schedule(data, datetime.now(UTC))
            rules.update(rule_id, data)
            activity.append(
                "rules",
                "rule re-armed",
                {"id": rule_id, "symbol": symbol, "side": side},
            )
            return rules_payload()
        return JSONResponse({"error": "rule not found"}, status_code=404)

    @app.post("/api/parse")
    def parse(payload: ParseRequest):
        provider = selected_provider()
        if provider is None:
            return JSONResponse(
                {"error": "set up an AI provider in Settings first"}, status_code=409
            )
        if not provider.model and provider.definition is None:
            return JSONResponse({"error": "load and choose a model first"}, status_code=409)
        if payload.rule_id and not any(
            rule["id"] == payload.rule_id for rule in rules.load()
        ):
            return JSONResponse({"error": "rule not found"}, status_code=404)
        result = parse_sentence(
            payload.text,
            provider,
            assets.assets,
            caller=app.state.ai_caller,
        )
        out = {
            "status": result.status,
            "question": result.question,
            "message": result.message,
            "rule": result.rule,
            "line": "",
            "warning": "",
        }
        if result.status == "ok" and result.rule is not None:
            result.rule["id"] = payload.rule_id or rules.next_id()
            price = None
            if app.state.market is not None:
                try:
                    quote = app.state.market.quote(result.rule["symbol"])
                    price = quote.get("price")
                except Exception:  # noqa: BLE001 - the estimate is optional
                    price = None
            if price is None:
                snapshot = market_snapshots([result.rule["symbol"]]).get(
                    result.rule["symbol"], {}
                )
                price = snapshot.get("price")
            out["line"] = describe(result.rule, price)
            limit = app.state.settings_store.load().max_order_size
            action = result.rule["action"]
            amount = None
            basis = ""
            if action.get("notional_usd") is not None:
                amount = Decimal(str(action["notional_usd"]))
                basis = " This check used the dollar amount you gave."
            elif action.get("quantity_shares") is not None:
                if price is None:
                    if limit is not None:
                        out["warning"] = (
                            "Maximum order size not checked: estimate unavailable "
                            f"for the ${limit} limit."
                        )
                else:
                    amount = Decimal(str(action["quantity_shares"])) * Decimal(
                        str(price)
                    )
                    basis = " This check used an estimated price."
            if limit is not None and amount is not None and amount > limit:
                out["warning"] = (
                    f"This is above your maximum order size of ${limit}; "
                    "the bot will not place it." + basis
                )
        return out

    @app.post("/api/rules/confirm")
    def confirm_rule(payload: ConfirmRuleRequest):
        data = dict(payload.rule)
        if data.get("type") == "schedule":
            data = _start_schedule(data, datetime.now(UTC))
        try:
            rule = Rule.from_json(data)
        except ValueError as error:
            return JSONResponse({"error": str(error)}, status_code=422)
        existing = {item["id"] for item in rules.load()}
        try:
            if rule.id in existing:
                rules.update(rule.id, rule.to_json())
                action = "updated"
            else:
                rules.add(rule.to_json())
                action = "saved"
        except ValueError as error:
            return JSONResponse({"error": str(error)}, status_code=422)
        activity.append(
            "rules",
            f"rule {action}",
            {"id": rule.id, "text": rule.text, "source": payload.source},
        )
        out = rules_payload()
        out["rule"] = rule.to_json()
        return out

    @app.get("/api/ai/providers")
    def get_providers():
        providers_list, selected_id = providers.load()
        if selected_id not in {item.id for item in providers_list}:
            selected_id = providers_list[0].id if providers_list else None
        return {
            "providers": [item.public() for item in providers_list],
            "selected_id": selected_id,
            "presets": PRESETS,
        }

    @app.post("/api/ai/providers")
    def save_provider(payload: ProviderRequest):
        providers_list, selected_id = providers.load()
        current = next(
            (item for item in providers_list if item.id == payload.id), None
        )
        provider_id = payload.id or f"p_{len(providers_list) + 1:04d}"
        if any(item.id == provider_id for item in providers_list) and current is None:
            return JSONResponse({"error": "provider id already exists"}, status_code=422)
        api_key = payload.api_key
        if api_key is None and current is not None:
            api_key = current.api_key
        try:
            provider = Provider.from_json(
                {
                    "id": provider_id,
                    "name": payload.name,
                    "base_url": payload.base_url,
                    "api_key": api_key or "",
                    "model": payload.model or "",
                    "preset": payload.preset,
                    "definition": payload.definition,
                }
            )
        except ValueError as error:
            return JSONResponse({"error": str(error)}, status_code=422)
        if current is None:
            providers_list.append(provider)
        else:
            index = providers_list.index(current)
            providers_list[index] = provider
        selected_id = provider.id
        providers.save(providers_list, selected_id)
        activity.append("settings", "AI provider saved", {"name": provider.name})
        return get_providers()

    @app.delete("/api/ai/providers/{provider_id}")
    def delete_provider(provider_id: str):
        providers_list, selected_id = providers.load()
        remaining = [item for item in providers_list if item.id != provider_id]
        if len(remaining) == len(providers_list):
            return JSONResponse({"error": "provider not found"}, status_code=404)
        if selected_id == provider_id:
            selected_id = remaining[0].id if remaining else None
        providers.save(remaining, selected_id)
        activity.append("settings", "AI provider removed")
        return get_providers()

    @app.post("/api/ai/providers/{provider_id}/select")
    def select_provider(provider_id: str):
        providers_list, _ = providers.load()
        if not any(item.id == provider_id for item in providers_list):
            return JSONResponse({"error": "provider not found"}, status_code=404)
        providers.save(providers_list, provider_id)
        return get_providers()

    @app.post("/api/ai/providers/{provider_id}/models")
    def provider_models(provider_id: str):
        providers_list, _ = providers.load()
        provider = next((item for item in providers_list if item.id == provider_id), None)
        if provider is None:
            return JSONResponse({"error": "provider not found"}, status_code=404)
        try:
            return {"models": list_models(provider)}
        except AiError as error:
            return JSONResponse({"error": str(error)}, status_code=502)

    @app.post("/api/ai/providers/{provider_id}/test")
    def provider_test(provider_id: str):
        providers_list, _ = providers.load()
        provider = next((item for item in providers_list if item.id == provider_id), None)
        if provider is None:
            return JSONResponse({"error": "provider not found"}, status_code=404)
        if not provider.model and provider.definition is None:
            return JSONResponse({"error": "load and choose a model first"}, status_code=409)
        messages = [
            {"role": "system", "content": "Return one small JSON object."},
            {
                "role": "user",
                "content": "Buy $100 of NVDA when it is 1% above its 5-minute average.",
            },
        ]
        result = check_provider(
            provider, messages, RULE_SCHEMA, caller=app.state.ai_caller
        )
        return result

    @app.post("/api/ai/providers/{provider_id}/parser-tests")
    def provider_parser_tests(provider_id: str):
        providers_list, _ = providers.load()
        provider = next((item for item in providers_list if item.id == provider_id), None)
        if provider is None:
            return JSONResponse({"error": "provider not found"}, status_code=404)
        if not provider.model and provider.definition is None:
            return JSONResponse({"error": "load and choose a model first"}, status_code=409)
        cases = [
            {
                "name": "simple once rule",
                "sentence": "Buy $100 of NVDA when it is 1% above its 5-minute average.",
                "assets": [{"symbol": "NVDA", "asset_class": "stock"}],
                "expect": "ok",
            },
            {
                "name": "each time is unsupported",
                "sentence": "Each time NVDA is at least 0.5% above its 30-minute average, buy $100 of it and sell 30 minutes after buying, one position at a time.",
                "assets": [{"symbol": "NVDA", "asset_class": "stock"}],
                "expect": "error",
            },
            {
                "name": "missing amount",
                "sentence": "Buy NVDA when it is 1% above its 5-minute average.",
                "assets": [{"symbol": "NVDA", "asset_class": "stock"}],
                "expect": "needs_clarification",
            },
            {
                "name": "balance in a buy size means cash",
                "sentence": "Buy $100 of NVDA with 10% of my balance when it is 1% above its 5-minute average.",
                "assets": [{"symbol": "NVDA", "asset_class": "stock"}],
                "expect": "ok",
            },
            {
                "name": "opinion",
                "sentence": "Looks like NVDA will go up today.",
                "assets": [{"symbol": "NVDA", "asset_class": "stock"}],
                "expect": "error",
            },
        ]
        passed = 0
        results = []
        for case in cases:
            result = parse_sentence(
                case["sentence"],
                provider,
                case["assets"],
                caller=app.state.ai_caller,
            )
            ok = result.status == case["expect"]
            passed += 1 if ok else 0
            results.append({"name": case["name"], "ok": ok, "status": result.status})
        return {"passed": passed, "total": len(cases), "results": results}

    @app.post("/api/ai/definition/test")
    def definition_test(payload: DefinitionTestRequest):
        try:
            return check_definition(
                payload.definition, payload.api_key, payload.model
            )
        except ValueError as error:
            return JSONResponse({"error": str(error)}, status_code=422)
        except AiError as error:
            return JSONResponse({"error": str(error)}, status_code=502)

    @app.get("/api/connections/alpaca")
    def get_alpaca_connection():
        keys = alpaca_keys.load()
        return {
            **keys.public(),
            "account_id": app.state.state_store.account_id,
            "source": alpaca_keys.source,
            "key_conflict": alpaca_keys.conflict,
        }

    @app.post("/api/connections/alpaca")
    def save_alpaca_connection(payload: AlpacaKeyUpdate):
        if app.state.state_store.state == BotState.RUNNING:
            return JSONResponse(
                {"error": "pause the bot before changing Alpaca keys"}, status_code=409
            )
        key_id = payload.key_id.strip()
        secret = payload.secret.strip()
        if bool(key_id) != bool(secret):
            return JSONResponse(
                {"error": "both key ID and secret are required"}, status_code=422
            )
        keys = AlpacaKeys(key_id=key_id, secret=secret, paper=payload.paper)
        alpaca_keys.save(keys)
        if keys.key_id:
            os.environ["ALPACA_API_KEY"] = keys.key_id
            os.environ["ALPACA_API_SECRET"] = keys.secret
        else:
            os.environ["ALPACA_API_KEY"] = ""
            os.environ["ALPACA_API_SECRET"] = ""
        os.environ["ALPACA_PAPER"] = "true" if keys.paper else "false"
        alpaca_keys._mark(keys)
        account_cache["at"] = 0.0
        account_cache["value"] = None
        activity.append(
            "safety",
            "Alpaca keys changed",
            {"paper": keys.paper, "account_id": app.state.state_store.account_id},
        )
        return {
            **keys.public(),
            "account_id": app.state.state_store.account_id,
            "source": alpaca_keys.source,
            "key_conflict": alpaca_keys.conflict,
        }

    @app.post("/api/trading-mode")
    def set_trading_mode(payload: TradingModeRequest):
        if payload.mode not in {"paper", "live"}:
            return JSONResponse({"error": "mode must be paper or live"}, status_code=422)
        old = app.state.settings
        if payload.mode == "live":
            keys = alpaca_keys.load()
            if not keys.key_id or not keys.secret or keys.paper:
                return JSONResponse(
                    {"error": "save a live Alpaca key first"}, status_code=409
                )
            if not old.limits_saved:
                return JSONResponse(
                    {"error": "save the safety limits first"}, status_code=409
                )
            if payload.typed != "LIVE":
                return JSONResponse({"error": "type LIVE to confirm"}, status_code=409)
            if (
                app.state.state_store.account_id
                and payload.account_id
                and payload.account_id != app.state.state_store.account_id
            ):
                return JSONResponse(
                    {"error": "account ID does not match"}, status_code=409
                )
        new = Settings(
            plan=old.plan,
            request_cap=old.request_cap,
            max_order_size=old.max_order_size,
            max_daily_loss_percent=old.max_daily_loss_percent,
            trading_mode=payload.mode,
            limits_saved=old.limits_saved,
        )
        app.state.settings_store.save(new)
        app.state.settings = new
        app.state.state_store.settings = new
        if payload.mode == "live":
            app.state.state_store.pause()
        activity.append(
            "safety",
            "trading mode changed",
            {"before": old.trading_mode, "after": payload.mode},
        )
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

    @app.get("/api/market/status")
    def market_status():
        return get_market().status()

    @app.get("/api/market/quote/{symbol}")
    def market_quote(symbol: str):
        return get_market().quote(symbol)

    @app.get("/api/market/bars/{symbol}")
    def market_bars(symbol: str, minutes: int = Query(default=30, ge=1, le=240)):
        live = get_market()
        bars = live.symbol_bars(symbol) or live.backfill(symbol, minutes)
        return {"symbol": symbol.strip().upper(), "bars": bars}

    @app.get("/spike/stream")
    def spike_stream():
        live_market = get_market()
        source = live_market.subscribe()
        status = live_market.status()

        def events():
            try:
                yield _write_sse(
                    {
                        "type": "status",
                        **status,
                        "source": status["mode"],
                        "sent_ms": now_ms(),
                    }
                )
                while True:
                    try:
                        event = source.get(timeout=15)
                    except queue.Empty:
                        event = {"type": "ping", "sent_ms": now_ms()}
                    yield _write_sse(event)
            finally:
                live_market.unsubscribe(source)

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
    if os.name == "nt" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "com.tdprt.desktop" / "TDPRT-data"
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
