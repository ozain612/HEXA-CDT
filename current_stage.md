# Current Stage

STOPPED after prep item 6 on branch `prep-before-0b`. Milestone 3 is complete and milestone 4 is not started. 0b is still open because the market-hours latency numbers have not been measured.

## Done

- Milestone 1: FastAPI state, local API protection, settings, safety limits, bot states, Activity store, account bar, rate limiter (`c34f283`).
- Milestone 2: pure trigger engine, 5-minute average, 50% bar minimum, New York session guard, no lookahead, fake broker and replay (`1c07bf7`).
- Post-2 fixes: backend entrypoint, saved plan drives the feed, Basic/IEX defaults (`1611324`).
- Milestone 3: parser and confirmation, Rules/Rules (Raw)/Command, Settings safety, Alpaca and AI provider cards, declarative API editor, masked keys (`63a0fee`, docs `80d6687`).
- Parser decision: "balance" in a cash gate or buy size means cash; "account value", "total" and plain "balance" elsewhere still ask. Golden set is 21 cases (`afc68ef`).
- 0b script: `scripts/measure-latency.mjs` plus `scripts/latency.html`; self-check and market-closed path work (`1836f81`). It measures a headless Chrome harness, not the Tauri window.
- Layout persistence: window bounds and Dockview split state are saved and restored; a missing monitor centers the window; Reset layout works (`be59184`). A minimized window no longer overwrites the saved bounds with `-32000` (`770c813`).
- Lint: `ruff` config and pin, safe fixes, `npm --prefix ui run lint` is `tsc --noEmit` (`407c45b`).
- GUI regression: `scripts/gui-regression.ps1` uses Windows UIAutomation only. It checks Eject, Move to and return on close (`2b9683c`).
- Milestone-4 execution API is fixed in `docs/milestone-4-execution.md`; `tests/test_execution.py` has 5 expected-failure tests for the write-ahead order, retry with the same client order ID, restart reconcile, red state and rejected state (`45276c0`).

## Verified

- `python -m pytest -q`: 48 passed, 5 xfailed.
- `python -m pytest tests/test_execution.py --runxfail -q`: 5 failed only on `NotImplementedError` from the milestone-4 stub.
- `python -m ruff check .`: pass.
- `npm --prefix ui run lint`: pass.
- `cargo test --manifest-path ui/src-tauri/Cargo.toml --lib`: 7 passed.
- `cargo build --release --manifest-path ui/src-tauri/Cargo.toml`: pass.
- `scripts/gui-regression.ps1`: `PASS: Eject, Move to, and return on close`.
- Manual minimize check: the saved `bounds_main` stayed valid after minimizing and killing the app.
- 0b self-check: 10 samples, `trade-to-receipt` median 1.0 ms and `receipt-to-draw` median 2.3 ms on the harness.
- 0b market-closed path: exit 2 with `Market closed. Next open: 2026-12-07T09:30:00-05:00. Nothing measured.`
- Release app launches with its bundled backend sidecar.

## Not verified

- Real 0b paper-stream latency during US market hours. The market was closed on 2026-12-05.
- Tray **Quit** clicked by hand. The plugin source confirms it kills the backend process group on Windows, and the automation attempts to open the tray menu failed, so it remains unchecked.
- Dockview split state by direct interaction; the build, the layout file and the window regression pass, but WebView2 localStorage was not inspected.
- A real AI provider call, live mode, and any real paper order.
- The 5 milestone-4 tests are expected failures, not green tests. They fail for the right reason today.
- Human review of `backend/rules.py`, replay fills, key handling, local API protection and the safety/trading-mode paths.

## Next

- Run 0b at the next US open: Monday 2026-12-07 09:30 ET. Record both numbers and set the targets in planning section 17.
- After 0b, start milestone 4 from `docs/milestone-4-execution.md`: implement `bot/execution.py`, make the 5 tests pass, remove their `xfail` marker, then add the live stream, Activity filters/export and the crash test.
- Keep live mode off.

STOPPED at: prep item 6 on `prep-before-0b`
Done: parser balance decision, 0b latency script, layout persistence, lint, GUI regression, milestone-4 API design and failing tests.
Not verified: market-hours latency, tray Quit by hand, real AI, live mode, real paper order.
Needs from me: a market-open retry for 0b, a hand check of tray Quit, and human review of the safety-critical files.
