from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

PLAN_CAPS = {"basic": 200, "algo_trader_plus": 10000}
PLAN_FEEDS = {"basic": "iex", "algo_trader_plus": "all", "custom": "custom"}
PLAN_SYMBOLS = {"basic": 30, "algo_trader_plus": None, "custom": None}
PLANS = set(PLAN_CAPS) | {"custom"}


class BotState(str, Enum):
    RUNNING = "running"
    PAUSED = "paused"
    HALTED = "halted"


class TradingMode(str, Enum):
    PAPER = "paper"
    LIVE = "live"


def as_decimal(value: Any) -> Decimal:
    return Decimal(str(value))


@dataclass
class SafetyLimits:
    max_order_size: Decimal = Decimal("500")
    max_daily_loss_percent: Decimal = Decimal("2")

    def blocks_buy(self, notional: Any) -> bool:
        return as_decimal(notional) > self.max_order_size

    def daily_loss_limit(self, start_equity: Any) -> Decimal:
        return as_decimal(start_equity) * self.max_daily_loss_percent / Decimal("100")

    def daily_loss_exceeded(self, start_equity: Any, current_equity: Any) -> bool:
        floor = as_decimal(start_equity) - self.daily_loss_limit(start_equity)
        return as_decimal(current_equity) < floor


def evaluate_order(side: str, notional: Any, limits: SafetyLimits) -> tuple[bool, str | None]:
    side = side.lower()
    if side not in {"buy", "sell"}:
        raise ValueError("side must be buy or sell")
    if side == "buy" and limits.blocks_buy(notional):
        return False, "above the maximum order size"
    return True, None


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    temp.replace(path)


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


@dataclass
class Settings:
    plan: str = "basic"
    request_cap: int = PLAN_CAPS["basic"]
    max_order_size: Decimal = Decimal("500")
    max_daily_loss_percent: Decimal = Decimal("2")
    trading_mode: str = TradingMode.PAPER.value
    limits_saved: bool = False

    @property
    def limits(self) -> SafetyLimits:
        return SafetyLimits(self.max_order_size, self.max_daily_loss_percent)

    def public(self) -> dict[str, Any]:
        return {
            "plan": self.plan,
            "request_cap": self.request_cap,
            "feed": PLAN_FEEDS.get(self.plan, "custom"),
            "stream_symbol_limit": PLAN_SYMBOLS.get(self.plan),
            "max_order_size": str(self.max_order_size),
            "max_daily_loss_percent": str(self.max_daily_loss_percent),
            "trading_mode": self.trading_mode,
            "limits_saved": self.limits_saved,
        }


def _normalise_settings(settings: Settings) -> Settings:
    if settings.plan not in PLANS:
        settings.plan = "basic"
    if settings.plan in PLAN_CAPS and settings.request_cap < 1:
        settings.request_cap = PLAN_CAPS[settings.plan]
    if settings.trading_mode not in {mode.value for mode in TradingMode}:
        settings.trading_mode = TradingMode.PAPER.value
    settings.limits_saved = bool(settings.limits_saved)
    if not settings.max_order_size.is_finite() or settings.max_order_size <= 0:
        settings.max_order_size = Decimal("500")
    if (
        not settings.max_daily_loss_percent.is_finite()
        or not Decimal("0") < settings.max_daily_loss_percent <= Decimal("100")
    ):
        settings.max_daily_loss_percent = Decimal("2")
    return settings


class SettingsStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> Settings:
        data = _read_json(self.path)
        try:
            plan = str(data.get("plan", "basic"))
            cap = data.get("request_cap")
            settings = Settings(
                plan=plan,
                request_cap=int(cap) if cap is not None else PLAN_CAPS.get(plan, PLAN_CAPS["basic"]),
                max_order_size=as_decimal(data.get("max_order_size", "500")),
                max_daily_loss_percent=as_decimal(data.get("max_daily_loss_percent", "2")),
                trading_mode=str(data.get("trading_mode", TradingMode.PAPER.value)),
                limits_saved=bool(data.get("limits_saved", False)),
            )

            env_plan = os.environ.get("TDPRT_PLAN")
            env_cap = os.environ.get("TDPRT_REQUEST_CAP")
            if env_plan:
                settings.plan = env_plan
                if not env_cap:
                    settings.request_cap = PLAN_CAPS.get(env_plan, settings.request_cap)
            if env_cap:
                try:
                    settings.request_cap = int(env_cap)
                except ValueError:
                    pass
            env_max = os.environ.get("TDPRT_MAX_ORDER_SIZE")
            if env_max:
                settings.max_order_size = as_decimal(env_max)
            env_loss = os.environ.get("TDPRT_MAX_DAILY_LOSS_PERCENT")
            if env_loss:
                settings.max_daily_loss_percent = as_decimal(env_loss)
            env_mode = os.environ.get("TDPRT_TRADING_MODE")
            if env_mode:
                settings.trading_mode = env_mode
            return _normalise_settings(settings)
        except (ArithmeticError, TypeError, ValueError):
            return Settings()

    def save(self, settings: Settings) -> None:
        _write_json(self.path, asdict(settings))


class BotStateStore:
    def __init__(self, path: Path, settings: Settings, clock: Callable[[], datetime] | None = None):
        self.path = Path(path)
        self.settings = settings
        self.clock = clock or (lambda: datetime.now(UTC))
        self.lock = threading.Lock()
        self.halt_reason: str | None = None
        self.daily_start_equity: str | None = None
        self.daily_start_date: str | None = None
        self.account_id: str | None = None
        data = _read_json(self.path)
        state = data.get("state", BotState.PAUSED.value)
        if state not in {item.value for item in BotState}:
            state = BotState.PAUSED.value
        if settings.trading_mode == TradingMode.LIVE.value and state == BotState.RUNNING.value:
            state = BotState.PAUSED.value
        self.state = BotState(state)
        self.halt_reason = data.get("halt_reason") if self.state == BotState.HALTED else None
        self.daily_start_equity = data.get("daily_start_equity")
        self.daily_start_date = data.get("daily_start_date")
        self.account_id = data.get("account_id")
        self._save()

    def _save(self) -> None:
        _write_json(
            self.path,
            {
                "state": self.state.value,
                "halt_reason": self.halt_reason,
                "daily_start_equity": self.daily_start_equity,
                "daily_start_date": self.daily_start_date,
                "account_id": self.account_id,
            },
        )

    def pause(self) -> BotState:
        with self.lock:
            if self.state == BotState.RUNNING:
                self.state = BotState.PAUSED
                self._save()
            return self.state

    def resume(self, confirm: bool = False) -> BotState:
        with self.lock:
            if self.state == BotState.HALTED and not confirm:
                raise ValueError("halted state needs manual confirmation to resume")
            self.state = BotState.RUNNING
            self.halt_reason = None
            self._save()
            return self.state

    def halt(self, reason: str) -> BotState:
        reason = reason.strip()
        if not reason:
            raise ValueError("a halt reason is required")
        with self.lock:
            self.state = BotState.HALTED
            self.halt_reason = reason
            self._save()
            return self.state

    def record_equity(self, equity: Any, account_id: str | None = None) -> None:
        with self.lock:
            today = self.clock().date().isoformat()
            if account_id and account_id != self.account_id:
                self.account_id = account_id
                self.daily_start_equity = None
            if self.daily_start_date != today:
                self.daily_start_date = today
                self.daily_start_equity = str(equity)
            if self.daily_start_equity is None:
                self.daily_start_equity = str(equity)
            if self.state != BotState.HALTED and self.settings.limits.daily_loss_exceeded(
                self.daily_start_equity, equity
            ):
                self.state = BotState.HALTED
                self.halt_reason = "daily loss limit"
            self._save()

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "state": self.state.value,
                "halt_reason": self.halt_reason,
                "daily_start_equity": self.daily_start_equity,
                "daily_start_date": self.daily_start_date,
                "account_id": self.account_id,
            }


SENSITIVE_PARTS = ("key", "secret", "token", "password", "authorization")


def redact(value: Any, key: str = "") -> Any:
    if key and any(part in key.lower() for part in SENSITIVE_PARTS):
        return "[redacted]"
    if isinstance(value, dict):
        return {name: redact(item, name) for name, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    return value


class ActivityLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.Lock()

    def append(self, kind: str, message: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        entry = {
            "time": datetime.now(UTC).isoformat(),
            "kind": kind,
            "message": message,
            "data": redact(data or {}),
        }
        line = json.dumps(entry, ensure_ascii=False, default=str)
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        return entry

    def read(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        with self.lock:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        items = []
        for line in lines:
            try:
                items.append(json.loads(line))
            except ValueError:
                continue
        return items[-limit:]


class RateLimiter:
    def __init__(
        self,
        cap: int,
        window_seconds: int = 60,
        safety: float = 0.9,
        bot_share: float = 0.5,
        clock: Callable[[], float] | None = None,
    ):
        self.window_seconds = window_seconds
        self.safety = safety
        self.bot_share = bot_share
        self.clock = clock or time.monotonic
        self.lock = threading.Lock()
        self.events: dict[str, deque[float]] = {"bot": deque(), "research": deque()}
        self.set_cap(cap)

    def set_cap(self, cap: int) -> None:
        with self.lock:
            self.cap = int(cap)
            self.effective_cap = max(1, int(self.cap * self.safety))
            self.bot_reserve = max(1, int(self.effective_cap * self.bot_share))
            self.research_limit = max(0, self.effective_cap - self.bot_reserve)

    def _trim(self, now: float) -> None:
        cutoff = now - self.window_seconds
        for events in self.events.values():
            while events and events[0] <= cutoff:
                events.popleft()

    def acquire(self, priority: str = "bot") -> bool:
        if priority not in self.events:
            raise ValueError("priority must be bot or research")
        with self.lock:
            now = self.clock()
            self._trim(now)
            total = sum(len(events) for events in self.events.values())
            if total >= self.effective_cap:
                return False
            if priority == "research" and len(self.events["research"]) >= self.research_limit:
                return False
            self.events[priority].append(now)
            return True

    def usage(self) -> dict[str, int]:
        with self.lock:
            now = self.clock()
            self._trim(now)
            bot = len(self.events["bot"])
            research = len(self.events["research"])
            return {
                "calls": bot + research,
                "cap": self.cap,
                "effective_cap": self.effective_cap,
                "bot_calls": bot,
                "research_calls": research,
                "bot_reserve": self.bot_reserve,
                "research_limit": self.research_limit,
            }
