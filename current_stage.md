# Current Stage

STOPPED at the end of milestone 4 code on branch `milestone-4-execution`. Milestone 3 is complete; milestone 4 is built and unit-tested. The one real paper order has not been placed yet, so the milestone is not closed.

## Done

- Milestone 1: FastAPI state, local API protection, settings, safety limits, bot states, Activity store, account bar, rate limiter (`c34f283`).
- Milestone 2: pure trigger engine, 5-minute average, 50% bar minimum, New York session guard, no lookahead, fake broker and replay (`1c07bf7`).
- Post-2 fixes: backend entrypoint, saved plan drives the feed, Basic/IEX defaults (`1611324`).
- Milestone 3: parser and confirmation, Rules/Rules (Raw)/Command, Settings safety, Alpaca and AI provider cards, declarative API editor, masked keys (`63a0fee`, docs `80d6687`).
- Parser decision: "balance" in a cash gate or buy size means cash; "account value", "total" and plain "balance" elsewhere still ask. Golden set is 21 cases (`afc68ef`).
- 0b script and both paper-stream runs (harness and in-app) are recorded in `planning.md` section 17 and `build.md`; 0b is closed (`f91eb36`).
- Layout persistence, lint, GUI regression, and tray behavior were completed before 0b.
- Milestone-4 key precedence: saved Settings Alpaca key now wins over `.env` (the previous `.env`-overrides wording in section 10.4 is superseded by the 2026-12-07 stale-key incident). The UI shows the source and warns when the two differ (`ebb8169`).
- Executor: write-ahead `PendingOrderStore`, one pending order per rule, same client order ID on every retry, restart reconcile, rejected/canceled -> failed, Activity entries (`f53f582`). Reconcile also stays pending when the broker lookup is unreachable, and `reject()` records a safety refusal (`92a31a1`).
- Shared market data: one connection, price from trades, 90-second stale check, reconnect with backoff, REST gap fill, delayed REST fallback, 406 banner; backend endpoints `/api/market/status`, `/api/market/quote/{symbol}`, `/api/market/bars/{symbol}` and a lazy bar backfill for the bot (`a16c9bf`, `e3d53ca`).
- Activity: filtered `/api/activity` (`kind`, `rule`, `symbol`, `q`), `/api/activity/export?format=csv|json`, an Activity panel with filters/search/export, and a History link per rule (`58ff37a`).
- Bot loop: its own process, reconciles before evaluating, reads the shared quote (90-second gate) and bars, evaluates once rules, applies the max-order-size safety check, then executes through the executor and paper broker (`92a31a1`). Paper only; it refuses to start in live mode.
- Red state: executed rules render red, failed rules render orange, and the Rules and Activity panels refresh every two seconds (`92a31a1`, `92a31a1` UI commit).

## Verified

- `python -m pytest -q`: 81 passed.
- `python -m ruff check .`: pass.
- `npm --prefix ui run lint`: pass.
- `cargo test --manifest-path ui/src-tauri/Cargo.toml --lib`: 7 passed.
- `cargo build --release --manifest-path ui/src-tauri/Cargo.toml`: pass.
- `scripts/gui-regression.ps1`: `PASS: Eject, Move to, and return on close`.
- 0b in-app paper-stream run (2026-12-07, SPY IEX, 391 s, 251 trades): receipt-to-drawn p95 12.9 ms (target `<= 16 ms`).

## Not verified

- A real paper order end to end: no rule has been created and run through the bot against the saved paper key yet. The unit/integration test covers one order, the red status and the Activity entry.
- The Activity export download inside WebView2 (a blob download) and the History link across separate Tauri windows.
- Daily-loss halting is driven by the backend account poll; the bot only honors the halted state it reads.
- Tray **Quit** clicked by hand; a real AI provider call; live mode.
- Human review of `bot/execution.py`, `bot/loop.py`, `bot/broker.py`, `backend/market_data.py`, key handling, local API protection and the safety/trading-mode paths.

## Next

1. Human reads the new safety-critical bot code.
2. Place one small real paper order during US market hours with a once rule, confirm it turns red, and confirm the history in Activity. Stop after that; milestone 4 closes when this passes.
3. Keep live mode off.

STOPPED at: end of milestone 4 code
Done: milestone 4 executor, shared market data with backfill, Activity filters/export/history, bot loop and paper broker, red/orange rule state, docs and tests; 81 tests pass.
Not verified: real paper order end to end, export download in WebView2, cross-window History, tray Quit by hand, real AI, live mode.
Needs from me: read the bot safety code, then allow one small paper order during market hours.
