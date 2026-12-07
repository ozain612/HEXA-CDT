import threading

import pytest

from backend.market_data import CONNECTION_LIMIT_BANNER, MarketData, StreamRefused


class Clock:
    def __init__(self, value=1000.0):
        self.value = value

    def __call__(self):
        return self.value


def _run_and_join(market: MarketData) -> None:
    market.start()
    market.thread.join(timeout=2)
    assert not market.thread.is_alive()


def test_trade_sets_price_and_age():
    clock = Clock(1000.0)
    seen = []

    def listen(symbols, on_trade, stop):
        on_trade({"symbol": "SPY", "price": 500.5, "trade_time_ms": 995_000})
        seen.append(tuple(symbols))
        stop.set()

    market = MarketData(["spy"], listen=listen, clock=clock)
    _run_and_join(market)

    quote = market.quote("SPY")
    assert seen == [("SPY",)]
    assert quote["price"] == 500.5
    assert quote["source"] == "stream"
    assert quote["age_seconds"] == 5.0
    assert quote["stale"] is False


def test_data_is_stale_after_ninety_seconds():
    clock = Clock(1000.0)
    market = MarketData(["SPY"], clock=clock)
    market._record({"symbol": "SPY", "price": 10, "trade_time_ms": 1_000_000}, "stream")

    clock.value = 1089.0
    assert market.is_stale("SPY") is False
    clock.value = 1091.0
    assert market.is_stale("SPY") is True
    assert market.quote("SPY")["stale"] is True


def test_missing_quote_is_stale():
    market = MarketData(["SPY"], clock=Clock())
    assert market.is_stale("SPY") is True
    assert market.quote("SPY")["price"] is None


def test_connection_limit_falls_back_to_delayed_polling():
    clock = Clock(1000.0)
    polled = []

    def listen(symbols, on_trade, stop):
        raise StreamRefused(406, "connection limit exceeded")

    def poll(symbol):
        polled.append(symbol)
        return {"symbol": symbol, "price": 42.0, "trade_time_ms": 999_000}

    market = MarketData(["SPY"], listen=listen, poll=poll, clock=clock)

    def sleep(_seconds):
        market._stop.set()

    market.sleep = sleep
    _run_and_join(market)

    status = market.status()
    assert status["mode"] == "delayed"
    assert status["banner"] == CONNECTION_LIMIT_BANNER
    assert polled == ["SPY"]
    assert market.quote("SPY")["source"] == "delayed"
    assert market.quote("SPY")["price"] == 42.0


def test_406_is_logged_once():
    events = []

    def log(kind, message, data):
        events.append((kind, message))

    def listen(symbols, on_trade, stop):
        raise StreamRefused(406, "connection limit exceeded")

    market = MarketData(["SPY"], listen=listen, poll=lambda symbol: None, log=log)

    def sleep(_seconds):
        market._stop.set()

    market.sleep = sleep
    _run_and_join(market)

    assert events == [("market", "stream refused (406)")]


def test_other_refusal_also_falls_back_without_406_banner():

    calls = {"listen": 0}

    def listen(symbols, on_trade, stop):
        calls["listen"] += 1
        raise StreamRefused(409, "insufficient subscription")

    market = MarketData(["SPY"], listen=listen, poll=lambda symbol: None)

    def sleep(_seconds):
        market._stop.set()

    market.sleep = sleep
    _run_and_join(market)

    assert market.status()["mode"] == "delayed"
    assert market.status()["banner"] is None


def test_drop_reconnects_and_fills_gap():
    clock = Clock(1000.0)
    calls = {"listen": 0}
    bars_requests = []
    events = []

    def log(kind, message, data):
        events.append((kind, message))

    def listen(symbols, on_trade, stop):

        calls["listen"] += 1
        if calls["listen"] == 1:
            on_trade({"symbol": "SPY", "price": 100.0, "trade_time_ms": 900_000})
            raise ConnectionError("dropped")
        on_trade({"symbol": "SPY", "price": 101.0, "trade_time_ms": 999_000})
        stop.set()

    def rest_bars(symbol, start_ms):
        bars_requests.append((symbol, start_ms))
        return [{"symbol": symbol, "close": 100.0}, {"symbol": symbol, "close": 100.5}]

    market = MarketData(
        ["SPY"], listen=listen, rest_bars=rest_bars, clock=clock, sleep=lambda _s: None, log=log
    )
    _run_and_join(market)

    assert calls["listen"] == 2
    assert market.reconnects == 1
    assert ("market", "market reconnect") in events

    assert market.gaps_filled == 2
    assert bars_requests == [("SPY", 900_000)]
    assert market.quote("SPY")["price"] == 101.0
    assert len(market.symbol_bars("SPY")) == 2


def test_subscribers_receive_trade_events():
    clock = Clock(1000.0)

    def listen(symbols, on_trade, stop):
        on_trade({"symbol": "NVDA", "price": 120.0, "trade_time_ms": 999_000})
        stop.set()

    market = MarketData(["NVDA"], listen=listen, clock=clock)
    listener = market.subscribe()
    _run_and_join(market)

    events = []
    while not listener.empty():
        events.append(listener.get_nowait())
    trades = [event for event in events if event.get("type") == "trade"]
    assert trades and trades[0]["symbol"] == "NVDA"
    assert trades[0]["price"] == 120.0


def test_stop_ends_the_thread():
    release = threading.Event()

    def listen(symbols, on_trade, stop):
        release.wait(1)

    market = MarketData(["SPY"], listen=listen, sleep=lambda _s: None)
    market.start()
    market.stop()
    release.set()
    market.thread.join(timeout=2)
    assert not market.thread.is_alive()

def test_backfill_fetches_bars_once_and_caches():
    clock = Clock(1000.0)
    calls = []

    def rest_bars(symbol, start_ms):
        calls.append((symbol, start_ms))
        return [{"symbol": symbol, "start": "2026-12-07T14:30:00Z", "close": 100.0}]

    market = MarketData(["SPY"], rest_bars=rest_bars, clock=clock)

    first = market.backfill("spy", 10)
    second = market.backfill("SPY", 10)

    assert first == second
    assert calls == [("SPY", int((1000.0 - 11 * 60) * 1000))]
    assert market.symbol_bars("SPY") == first


def test_backfill_failure_cools_down():
    clock = Clock(1000.0)
    calls = []

    def rest_bars(symbol, start_ms):
        calls.append(symbol)
        raise ConnectionError("down")

    market = MarketData(["SPY"], rest_bars=rest_bars, clock=clock)

    assert market.backfill("SPY") == []
    assert market.backfill("SPY") == []
    clock.value += 31
    assert market.backfill("SPY") == []
    assert calls == ["SPY", "SPY"]

def test_rest_bars_encodes_the_start_timestamp():
    from unittest.mock import patch

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b'{"bars": []}'

    with patch("backend.market_data.urllib.request.urlopen", return_value=Response()) as opener:
        MarketData._rest_bars_rest("NVDA", 0)

    url = opener.call_args.args[0].full_url
    assert "%2B00%3A00" in url



@pytest.mark.xfail(
    strict=True,
    reason=(
        "not built: the stream subscribes to every symbol and there is no "
        "per-symbol delayed overflow past the plan limit; priority order is "
        "also absent from market_symbols()"
    ),
)
def test_thirty_one_symbols_keep_thirty_on_the_stream_and_delay_the_rest():
    clock = Clock(1000.0)
    symbols = [f"S{index:02d}" for index in range(31)]
    listened = []
    polled = []

    def listen(seen, on_trade, stop):
        listened.append(tuple(seen))
        stop.set()

    def poll(symbol):
        polled.append(symbol)
        return {"symbol": symbol, "price": 10.0, "trade_time_ms": 999_000}

    market = MarketData(symbols, listen=listen, poll=poll, clock=clock)
    market.symbol_limit = 30
    _run_and_join(market)

    assert listened == [tuple(symbols[:30])]
    assert polled == [symbols[30]]
    assert market.status()["mode"] == "live"
    assert market.quote(symbols[30])["source"] == "delayed"

