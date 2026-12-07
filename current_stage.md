# Current Stage

STOPPED after the paper-gate prep on branch `paper-gate-prep` (not pushed): the gate checker, the reconcile safety fix, the crash test and the gate runbook are in. Milestone 4 is merged, and milestone 5 rows, validation, live prices, age/source and preview charts are built and tested. The paper-test gate itself (about a week of running) has not started.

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
- Gate item 1: the release app was rebuilt and run; the Assets table scrolls horizontally in a narrow pane and the preview sits below the table, so TODAY, Chart and Remove stay reachable (`876198c`).
- Gate item 2: the candle builder moved to `ui/src/candle.ts` and has five `node:test` cases with fixed trades (`91f4e9d`).
- Gate item 3: a strict-xfail test records that symbol priority, the 30-symbol stream cap and per-symbol delayed overflow are not built (`a9c59ae`).
- Gate item 4: `scripts/daily_summary.py` counts the day's orders, rejections, stale stops, reconnects, 406 banners, halts and restarts (numbers only, never event data); the backend logs 406 and reconnect events and the bot logs `bot started` (`c63987c`).
- Gate item 5: tests pin the state-read path (corrupt state reads as paused, no order) and the account-poll path. When the poll failed the bot stayed running and could trade; the follow-up decision below fixes that (`9b358fa`, `777dff9`).
- Gate item 6: the crypto asset-box question is written down, not decided (`d8fed3f`).
- Account-poll fail-safe: the backend exposes `fresh`/`age_seconds`; the bot blocks BUYS (Activity `waiting: account data unavailable`, once per rule) when cash/equity is missing or older than 90 seconds, never blocks SELLS, and resumes when fresh data returns. It does not halt, and daily-loss halting is unchanged when the poll works (`777dff9`).
- Crypto: removed from the asset box UI; the parser and the assets API reject it with "crypto is not supported yet"; it moves to a later milestone (`777dff9`).
- Paper-gate checker: `scripts/gate_check.py` checks seven invariants over the Activity log, pending orders, rules and settings (one order per once rule, every send settled, no order while paused/halted, no order on stale data, no buy over the max, no key-like string in logs, retries reuse the client order ID). It prints counts, rule IDs and file names only; exit 0/1/2; 16 tests.
- Reconcile safety fix: `reconcile()` no longer re-sends an order the broker never got (`_settle(resubmit=False)`); only `execute()` resubmits a pending order, with the same client order ID. Every `order sent` now records `age_seconds`, and `bot started` records the state.
- Crash test: `scripts/crash_test.py` hard-kills a fake-broker bot at ten offsets (before the send to after the fill), restarts it, and requires exactly one broker order, one client order ID, the rule executed and no pending order.
- Gate runbook: `docs/paper-gate.md` (start the bot with the app's port and token, daily checks, crash test, pass criteria) and `docs/paper-gate-log.md` (one row per trading day).
- Doc sync in the Downloads copies (not in this repo): `todo.md` uses plan 16.7 for M7, holds 7b/14b until plan 5.9 exists, puts the background-job machinery in M12 and reuses it in M13, adds milestone 17 (crypto), and ticks the carried-over layout/lint/launcher items; `ui.md` marks the cylinder 5.9 note as on hold. `planning.md` section 15 moves the stream switch to milestone 4.

## Verified

- `python -m pytest -q`: 120 passed, 1 xfailed.
- `python -m ruff check .`: pass.
- `npm --prefix ui run lint`: pass.
- `node --test tests/candle.test.ts`: 5 passed.
- `cargo test --manifest-path ui/src-tauri/Cargo.toml --lib`: 7 passed.
- `cargo build --release --manifest-path ui/src-tauri/Cargo.toml`: pass.
- `scripts/gui-regression.ps1`: `PASS: Eject, Move to, and return on close`.
- 0b in-app paper-stream run (2026-12-07, SPY IEX, 391 s, 251 trades): receipt-to-drawn p95 12.9 ms (target `<= 16 ms`).
- Real backend stream with the saved paper key: NVDA quote 130.95 at 0.6 s old, source `stream`; `/api/market/bars/NVDA` returned 5 one-minute bars after the URL fix.
- Dry bot loop against the real backend (real quote and bars, fake broker): exactly one simulated order, rule red, Activity `waiting for data`, `order sent`, `order filled`.
- Real paper order (2026-12-07 12:09 ET): one NVDA fill, 0.038203004 shares at $130.618 ($4.99), broker order ID `36c34862-de51-4884-a90c-fc3ef5222de0`; rule `r_0001` is red, pending orders empty, bot paused after the run.
- Real `/api/assets/rows` with the saved paper key: NVDA at 131.07 (0.9 s old, `stream`), 1.038203004 shares, average 148.179, value $136.08, unrealized -$17.76, today -5.47%; ABDF returned `no trades`. An invalid symbol `ZZZZZZ` was rejected 422 by the live Alpaca check and not saved.
- Real re-arm check with the saved paper key: `POST /api/rules/r_0001/rearm` on the held NVDA rule returned 409 `needs_confirm` and did not re-arm.
- Running release app (2026-12-07): the Assets tab showed NVDA around 130.04 and ABDF `no trades`; the 536 px pane scrolled to Chart; the preview chart expanded and collapsed; export wrote `activity.csv` (1790 B) and `activity.json` (3279 B) to Downloads.
- `python scripts/daily_summary.py` on the real data folder (2026-12-07): orders sent 1, filled 1, rejections 0, stale stops 2, no keys printed.
- `python scripts/daily_summary.py` (2026-12-08): every count 0 (the app was opened after midnight and the bot was not run).
- Release rebuild (2026-12-08): the release app started the bundled `backend-spike.exe` from `ui/src-tauri/target/release`, and the saved paper key was used: Cash $99,846.15, Equity $99,980.89, PAPER, Paused, connected.
- Account gate: a failed poll leaves the bot running with `fresh` false and recovers on the next success; the bot blocks a BUY, logs one waiting entry, and buys after recovery; the gate returns false for a sell side. There is no sell execution yet.
- `python scripts/gate_check.py` on the real data folder (2026-12-08): 6/7, only "no order on stale data" fails because the 2026-12-07 order predates the `age_seconds` field; `--since 2026-12-08` gives 7/7 PASS.
- `python scripts/crash_test.py`: 10/10 PASS (phases before send, before fill and after fill); every run leaves one broker order, one client order ID, the rule executed and no pending order.

## Not verified

- The pixel-level look of the running window (the UI tree was checked; no screenshot review).
- Symbol priority and the "delayed" label beyond the 30-symbol Basic limit (recorded as a strict-xfail test, not built); the rows use a 3-second poll over the shared stream instead of a per-window push.
- The bot reading live account freshness from the real backend and Alpaca (unit-tested with fakes; no live bot run this time).
- The History link across separate Tauri windows.
- The SELL re-arm check ("Nothing held, nothing to arm") is deferred because the rule engine only accepts BUY until milestone 6; the amber Waiting rule chip has no rule state to bind to yet.
- Tray **Quit** clicked by hand; a real AI provider call; live mode.
- Human review of `bot/execution.py`, `bot/loop.py`, `bot/broker.py`, `backend/market_data.py`, `backend/assets_view.py`, key handling, local API protection and the safety/trading-mode paths. This now includes the `_settle(resubmit=...)` change and the `age_seconds` / `bot started` state fields.
- The fixed bot against the real broker after the reconcile change (the crash test uses a fake broker; the real paper key path was last run before this fix).
- The paper gate itself (about a week of running); the checker and runbook are ready but no gate day is logged yet.

## Next

1. Run the paper gate per `docs/paper-gate.md`: five trading days, a check before each row in `docs/paper-gate-log.md`, and the crash test at the start and after any bot change.
2. Have a human read the safety-critical diff (`bot/execution.py`, `bot/loop.py`, `bot/main.py`) before trusting the gate.
3. After the gate passes: milestone 6. Keep live mode off until then.

STOPPED at: paper-gate prep on `paper-gate-prep` (not pushed) — checker, reconcile fix, crash test and runbook are in; the gate itself has not started
Done: `scripts/gate_check.py` (7 invariants, 16 tests); reconcile never re-sends and every send records the quote age; `bot started` records the state; `scripts/crash_test.py` (10/10 hard-kill runs); `docs/paper-gate.md` and `docs/paper-gate-log.md`; `planning.md` section 15 sync and the Downloads `todo.md`/`ui.md` sync; 120 tests pass, 1 xfailed; ruff, UI lint and 5 candle tests pass.
Not verified: the fixed bot against the real broker; the paper gate week; pixel-level UI look, symbol priority beyond 30, the bot reading live account freshness from Alpaca, cross-window History, SELL execution and re-arm (M6), amber Waiting chip, tray Quit by hand, real AI, live mode.
Needs from me: read the safety-critical diff, then run the gate for about a week before milestone 6.

