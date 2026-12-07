# Current Stage

STOPPED at the end of milestone 5 code on branch `milestone-5-data-assets`. Milestone 4 is merged into `main`. Milestone 5 rows, validation, live prices, age/source and preview charts are built and tested; the skipped checklist items are listed below. The paper-test gate before milestone 6 is next and needs about a week of running.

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
- Red state: executed rules render red, failed rules render orange, and the Rules and Activity panels refresh every two seconds (`92a31a1`).
- Bar REST URL fix: the `start` timestamp is URL-encoded, so gap fill and backfill work against Alpaca (`2c7998b`).
- Real paper order: rule `r_0001` (NVDA, 5-minute average, $5) was resumed, the bot ran against the saved paper key, and the order filled: `36c34862-de51-4884-a90c-fc3ef5222de0`, 0.038203004 NVDA at $130.618. The rule is `executed` with `executed_at`, the pending file is empty, the state is paused, and Activity has `order sent` and `order filled` (`9ad256a` docs; rule written to the app data folder).
- Asset rows: `/api/assets/rows` joins the shared quote, an Alpaca snapshot (delayed fallback, previous close) and the paper positions, and returns price, age, source, quantity, average buy, value, unrealized P/L and today's change per asset. The Assets tab shows them in a table with age, `quiet`, `no trades`, a stale row style, a delayed tag and a market banner, refreshed every three seconds. Rows expand to a lazy 30-minute candlestick preview from `/api/market/bars`.
- Asset validation: adding a stock now checks Alpaca's tradable list when a key is saved (invalid symbols get 422 and are not saved); the format check still runs without a key. Crypto is format-checked only.
- Stream detail now changes from `connecting` to `streaming N symbols` once the subscription is accepted.
- Re-arm safety: re-arming a BUY while the symbol is still held returns 409 with `needs_confirm`, records the re-arm in Activity with side and symbol, and only re-arms after the UI confirmation. The bot-status chip is green when running, grey when paused, red when halted.

## Verified

- `python -m pytest -q`: 88 passed.
- `python -m ruff check .`: pass.
- `npm --prefix ui run lint`: pass.
- `cargo test --manifest-path ui/src-tauri/Cargo.toml --lib`: 7 passed.
- `cargo build --release --manifest-path ui/src-tauri/Cargo.toml`: pass.
- `scripts/gui-regression.ps1`: `PASS: Eject, Move to, and return on close`.
- 0b in-app paper-stream run (2026-12-07, SPY IEX, 391 s, 251 trades): receipt-to-drawn p95 12.9 ms (target `<= 16 ms`).
- Real backend stream with the saved paper key: NVDA quote 130.95 at 0.6 s old, source `stream`; `/api/market/bars/NVDA` returned 5 one-minute bars after the URL fix.
- Dry bot loop against the real backend (real quote and bars, fake broker): exactly one simulated order, rule red, Activity `waiting for data`, `order sent`, `order filled`.
- Real paper order (2026-12-07 12:09 ET): one NVDA fill, 0.038203004 shares at $130.618 ($4.99), broker order ID `36c34862-de51-4884-a90c-fc3ef5222de0`; rule `r_0001` is red, pending orders empty, bot paused after the run.
- Real `/api/assets/rows` with the saved paper key: NVDA at 131.07 (0.9 s old, `stream`), 1.038203004 shares, average 148.179, value $136.08, unrealized -$17.76, today -5.47%; ABDF returned `no trades`. An invalid symbol `ZZZZZZ` was rejected 422 by the live Alpaca check and not saved.
- Real re-arm check with the saved paper key: `POST /api/rules/r_0001/rearm` on the held NVDA rule returned 409 `needs_confirm` and did not re-arm.

## Not verified

- The Assets table and preview chart rendered inside the running Tauri window (the code compiles; no visual check).
- Crypto: accepted by the format check but not validated against Alpaca and not carried by the stock stream.
- Symbol priority and the "delayed" label beyond the 30-symbol Basic limit (the box has 2 symbols); the rows use a 3-second poll over the shared stream instead of a per-window push.
- The candle-builder replay test (the builder lives in the UI; there is no JS test harness).
- The Activity export download inside WebView2 (a blob download) and the History link across separate Tauri windows.
- Daily-loss halting is driven by the backend account poll; the bot only honors the halted state it reads.
- The SELL re-arm check ("Nothing held, nothing to arm") is deferred because the rule engine only accepts BUY until milestone 6; the amber Waiting rule chip has no rule state to bind to yet.
- Tray **Quit** clicked by hand; a real AI provider call; live mode.
- Human review of `bot/execution.py`, `bot/loop.py`, `bot/broker.py`, `backend/market_data.py`, `backend/assets_view.py`, key handling, local API protection and the safety/trading-mode paths.

## Next

1. Paper-test gate (build.md section 6): run milestones 0-5 on paper for about a week, read Activity daily, test the kill switch, and review safety defaults before milestone 6.
2. Finish checklist leftovers if wanted: M5 symbol priority, crypto validation/feed, a UI candle-builder test, and the SELL re-arm check once sells exist in milestone 6.
3. Keep live mode off.

## Open questions

- **Crypto in the asset box.** Crypto is offered in the asset box, the parser accepts `asset_class: "crypto"`, and it is format-checked only: not validated against Alpaca and not carried by the stock stream. Should Crypto be removed from the asset box until validation and a stream exist, or stay with a clear "not validated" note? Not decided.

STOPPED at: end of milestone 5 code
Done: milestone 5 asset rows (live price, age, delayed fallback, positions, P/L, today's change), Alpaca tradable-list check for stocks, Assets table with banners and lazy preview charts, BUY re-arm confirmation with Activity record and bot-state colors, docs and tests; 88 tests pass.
Not verified: rows/preview in the running Tauri UI, crypto validation and stream, symbol priority beyond 30, candle-builder test, export download in WebView2, cross-window History, SELL re-arm (no sell rules yet), amber Waiting chip, daily-loss halt without the UI, tray Quit by hand, real AI, live mode.
Needs from me: run the paper-test gate for about a week and read the safety-critical code before milestone 6.

