"""One shared market-data stream with age tracking, reconnect and delayed fallback."""

from __future__ import annotations

import json
import os
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

STALE_SECONDS = 90
CONNECTION_LIMIT_BANNER = "another connection is using these keys"


class StreamRefused(RuntimeError):
    """The provider refused the stream; the code is Alpaca's error code."""

    def __init__(self, code: int | None, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Quote:
    symbol: str
    price: float
    trade_time_ms: int
    received_ms: int
    source: str


def _iso_to_ms(value: str) -> int:
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return int(moment.timestamp() * 1000)


def _headers() -> dict[str, str]:
    return {
        "APCA-API-KEY-ID": os.environ.get("ALPACA_API_KEY", ""),
        "APCA-API-SECRET-KEY": os.environ.get("ALPACA_API_SECRET", ""),
    }


class MarketData:
    def __init__(
        self,
        symbols: list[str] | Callable[[], list[str]],
        feed: str = "iex",
        *,
        listen: Callable[[list[str], Callable[[dict], None], threading.Event], None]
        | None = None,
        poll: Callable[[str], dict | None] | None = None,
        rest_bars: Callable[[str, int], list[dict]] | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
        poll_interval: float = 5.0,
        log: Callable[[str, str, dict], None] | None = None,
    ):
        self._symbols_arg = symbols
        self.feed = "all" if feed in {"all", "sip"} else "iex"
        self._listen = listen or self._listen_ws
        self._poll = poll or self._poll_rest
        self._rest_bars = rest_bars or self._rest_bars_rest
        self.clock = clock
        self.sleep = sleep
        self.poll_interval = poll_interval
        self._log = log
        self.lock = threading.Lock()
        self.listeners: list[queue.Queue] = []
        self.quotes: dict[str, Quote] = {}
        self.bars: dict[str, list[dict]] = {}
        self._backfilled: dict[str, float] = {}
        self.mode = "starting"
        self.detail = "starting"
        self.banner: str | None = None
        self.reconnects = 0
        self.gaps_filled = 0
        self.last_trade_ms: int | None = None
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None

    @property
    def symbols(self) -> list[str]:
        value = self._symbols_arg() if callable(self._symbols_arg) else self._symbols_arg
        return [item.strip().upper() for item in value if item and item.strip()]

    def start(self) -> None:
        if self.thread is not None:
            return
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()

    def subscribe(self) -> queue.Queue:
        listener: queue.Queue = queue.Queue(maxsize=200)
        with self.lock:
            self.listeners.append(listener)
        return listener

    def unsubscribe(self, listener: queue.Queue) -> None:
        with self.lock:
            if listener in self.listeners:
                self.listeners.remove(listener)

    def _log_event(self, message: str, data: dict) -> None:
        if self._log is None:
            return
        try:
            self._log("market", message, data)
        except Exception:  # noqa: BLE001 - logging must not stop the stream
            return

    def _set(self, mode: str, detail: str, banner: str | None = None) -> None:
        with self.lock:
            if (self.mode, self.detail, self.banner) == (mode, detail, banner):
                return
            self.mode, self.detail, self.banner = mode, detail, banner
        self._publish(
            {
                "type": "status",
                "source": mode,
                "mode": mode,
                "detail": detail,
                "banner": banner,
            }
        )

    def _publish(self, event: dict) -> None:
        with self.lock:
            listeners = list(self.listeners)
        for listener in listeners:
            try:
                listener.put_nowait(event)
            except queue.Full:
                continue

    def _record(self, event: dict, source: str) -> None:
        symbol = str(event.get("symbol", "")).strip().upper()
        try:
            price = float(event["price"])
        except (KeyError, TypeError, ValueError):
            return
        if not symbol or price <= 0:
            return
        trade_time_ms = int(event.get("trade_time_ms") or self.clock() * 1000)
        now_ms = int(self.clock() * 1000)
        with self.lock:
            self.quotes[symbol] = Quote(symbol, price, trade_time_ms, now_ms, source)
            self.last_trade_ms = max(self.last_trade_ms or 0, trade_time_ms)
        self._publish(
            {
                "type": "trade",
                "symbol": symbol,
                "price": price,
                "size": event.get("size", 0),
                "trade_time_ms": trade_time_ms,
                "sent_ms": now_ms,
                "source": source,
            }
        )

    def quote(self, symbol: str) -> dict:
        symbol = symbol.strip().upper()
        with self.lock:
            item = self.quotes.get(symbol)
        if item is None:
            return {
                "symbol": symbol,
                "price": None,
                "age_seconds": None,
                "stale": True,
                "source": None,
            }
        age = max(0.0, self.clock() - item.trade_time_ms / 1000)
        return {
            "symbol": symbol,
            "price": item.price,
            "age_seconds": round(age, 3),
            "stale": age > STALE_SECONDS,
            "source": item.source,
            "trade_time_ms": item.trade_time_ms,
        }

    def is_stale(self, symbol: str, max_age: float = STALE_SECONDS) -> bool:
        with self.lock:
            item = self.quotes.get(symbol.strip().upper())
        if item is None:
            return True
        return self.clock() - item.trade_time_ms / 1000 > max_age

    def symbol_bars(self, symbol: str) -> list[dict]:
        with self.lock:
            return list(self.bars.get(symbol.strip().upper(), []))

    def backfill(self, symbol: str, minutes: int = 30) -> list[dict]:
        symbol = symbol.strip().upper()
        now = self.clock()
        with self.lock:
            existing = self.bars.get(symbol)
            if existing:
                return list(existing)
            if now - self._backfilled.get(symbol, 0.0) < 30:
                return []
            self._backfilled[symbol] = now
        start_ms = int((now - (minutes + 1) * 60) * 1000)
        try:
            bars = self._rest_bars(symbol, start_ms)
        except Exception:  # noqa: BLE001 - a backfill failure is not fatal
            return []
        if bars:
            with self.lock:
                self.bars[symbol] = bars
        return bars

    def status(self) -> dict:
        with self.lock:
            mode, detail, banner = self.mode, self.detail, self.banner
            reconnects, gaps = self.reconnects, self.gaps_filled
            last = self.last_trade_ms
        last_age = None if last is None else round(max(0.0, self.clock() - last / 1000), 3)
        return {
            "mode": mode,
            "detail": detail,
            "banner": banner,
            "reconnects": reconnects,
            "gaps_filled": gaps,
            "symbols": self.symbols,
            "last_trade_age_seconds": last_age,
        }

    def _run(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            symbols = self.symbols
            if not symbols:
                self._set("idle", "no symbols to stream")
                self._stop.wait(2)
                continue
            try:
                self._set("live", "connecting")
                self._listen(symbols, self._on_trade, self._stop)
                self._set("down", "stream closed")
            except StreamRefused as error:
                if error.code == 406:
                    self._set("delayed", error.message, CONNECTION_LIMIT_BANNER)
                    self._log_event("stream refused (406)", {"detail": error.message})
                else:
                    label = f"stream refused ({error.code})" if error.code else "stream refused"
                    self._set("delayed", error.message or label)
                self._poll_loop()
                return
            except Exception as error:  # noqa: BLE001 - any drop must fall back
                self._set("down", type(error).__name__)
            if self._stop.is_set():
                return
            self._fill_gap()
            self.reconnects += 1
            self._log_event("market reconnect", {"reconnects": self.reconnects})
            self.sleep(backoff)
            backoff = min(backoff * 2, 30)

    def _on_trade(self, event: dict) -> None:
        self._record(event, "stream")

    def _poll_loop(self) -> None:
        while not self._stop.is_set():
            for symbol in self.symbols:
                try:
                    trade = self._poll(symbol)
                except Exception:  # noqa: BLE001 - polling failure is not fatal
                    trade = None
                if trade:
                    self._record(trade, "delayed")
            self.sleep(self.poll_interval)

    def _fill_gap(self) -> None:
        last = self.last_trade_ms
        if last is None:
            return
        filled = 0
        for symbol in self.symbols:
            try:
                bars = self._rest_bars(symbol, last)
            except Exception:  # noqa: BLE001 - a gap fill failure is not fatal
                continue
            if not bars:
                continue
            with self.lock:
                self.bars.setdefault(symbol, []).extend(bars)
            filled += len(bars)
        if filled:
            self.gaps_filled += filled

    def _listen_ws(
        self,
        symbols: list[str],
        on_trade: Callable[[dict], None],
        stop: threading.Event,
    ) -> None:
        from websockets.sync.client import connect

        key = os.environ.get("ALPACA_API_KEY", "")
        secret = os.environ.get("ALPACA_API_SECRET", "")
        if not key or not secret:
            raise StreamRefused(None, "missing Alpaca credentials")
        url = os.environ.get("ALPACA_STREAM_URL") or (
            f"wss://stream.data.alpaca.markets/v2/{'sip' if self.feed == 'all' else 'iex'}"
        )
        with connect(url, open_timeout=10) as socket:
            socket.send(json.dumps({"action": "auth", "key": key, "secret": secret}))
            for message in self._messages(socket.recv(timeout=10)):
                self._raise_on_error(message)
            socket.send(json.dumps({"action": "subscribe", "trades": symbols}))
            self._set("live", f"streaming {len(symbols)} symbols")
            while not stop.is_set():
                try:
                    raw = socket.recv(timeout=5)
                except TimeoutError:
                    continue
                for message in self._messages(raw):
                    self._raise_on_error(message)
                    if message.get("T") == "t" and message.get("S") and "p" in message:
                        on_trade(
                            {
                                "symbol": message["S"],
                                "price": message["p"],
                                "size": message.get("s", 0),
                                "trade_time_ms": _iso_to_ms(message["t"]),
                            }
                        )

    @staticmethod
    def _messages(raw: str) -> list[dict]:
        try:
            data = json.loads(raw)
        except ValueError:
            return []
        return data if isinstance(data, list) else [data]

    @staticmethod
    def _raise_on_error(message: dict) -> None:
        if message.get("T") == "error":
            raise StreamRefused(message.get("code"), str(message.get("msg", "stream error")))

    @staticmethod
    def _poll_rest(symbol: str) -> dict | None:
        request = urllib.request.Request(
            f"https://data.alpaca.markets/v2/stocks/{symbol}/trades/latest?feed=iex",
            headers=_headers(),
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                data = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, ValueError):
            return None
        trade = data.get("trade") if isinstance(data, dict) else None
        if not isinstance(trade, dict) or "p" not in trade or "t" not in trade:
            return None
        return {
            "symbol": symbol,
            "price": trade["p"],
            "size": trade.get("s", 0),
            "trade_time_ms": _iso_to_ms(trade["t"]),
        }

    @staticmethod
    def _rest_bars_rest(symbol: str, start_ms: int) -> list[dict]:
        start = datetime.fromtimestamp(start_ms / 1000, UTC).isoformat()
        request = urllib.request.Request(
            "https://data.alpaca.markets/v2/stocks/"
            f"{symbol}/bars?timeframe=1Min&start={urllib.parse.quote(start)}&feed=iex&limit=1000",
            headers=_headers(),
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            data = json.loads(response.read().decode("utf-8"))
        bars = data.get("bars") if isinstance(data, dict) else None
        return [
            {
                "symbol": symbol,
                "start": bar.get("t"),
                "open": bar.get("o"),
                "high": bar.get("h"),
                "low": bar.get("l"),
                "close": bar.get("c"),
                "volume": bar.get("v", 0),
            }
            for bar in bars or []
            if isinstance(bar, dict)
        ]
