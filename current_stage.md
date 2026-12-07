# Current Stage

STOPPED at 0b on branch `prep-before-0b`. Milestone 3 is complete and milestone 4 is not started. 0b latency was measured on the real paper stream during US market hours, both on the harness and in the real Tauri app.

## Done

- Milestone 1: FastAPI state, local API protection, settings, safety limits, bot states, Activity store, account bar, rate limiter (`c34f283`).
- Milestone 2: pure trigger engine, 5-minute average, 50% bar minimum, New York session guard, no lookahead, fake broker and replay (`1c07bf7`).
- Post-2 fixes: backend entrypoint, saved plan drives the feed, Basic/IEX defaults (`1611324`).
- Milestone 3: parser and confirmation, Rules/Rules (Raw)/Command, Settings safety, Alpaca and AI provider cards, declarative API editor, masked keys (`63a0fee`, docs `80d6687`).
- Parser decision: "balance" in a cash gate or buy size means cash; "account value", "total" and plain "balance" elsewhere still ask. Golden set is 21 cases (`afc68ef`).
- 0b script: `scripts/measure-latency.mjs` plus `scripts/latency.html`; self-check and market-closed path work (`1836f81`). It measures a headless Chrome harness, not the Tauri window.
- 0b harness run (paper, SPY, US market open, 15 min, not stopped early): `latency-0b-results.txt` / `latency-2026-12-07.txt`.
- 0b in-app run: dev-only `latency-dev.jsonl` written by the chart (`TDPRT_DEV_LATENCY_LOG=1`), release app, SPY, 391 s, 251 trades. Root cause of the earlier 0 trades was stale `.env` keys overriding the saved Settings key (`auth failed`); stale files moved to `.env.stale-2026-12-07.bak`, and the feed now reports auth failure instead of claiming `subscribed`.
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
- 0b harness paper-stream run (2026-12-07 09:54:10 ET end, SPY IEX, 15 min, 674 trades): trade-to-receipt min=63.0 median=73.0 p95=212.0 max=1030.0 ms; receipt-to-draw min=0.4 median=1.4 p95=9.3 max=50.4 ms. Harness only, not the Tauri window.
- 0b in-app paper-stream run (2026-12-07 10:57:30-11:04:01 EST, SPY IEX, 391 s, 251 trades): trade-to-receipt min=71.0 median=77.0 p95=168.0 max=2324.0 ms; receipt-to-draw min=0.4 median=1.8 p95=12.9 max=18.3 ms. Receipt-to-draw p95 passes the 16 ms target; one max sample (18.3 ms) is above it.
- Release app launches with its bundled backend sidecar.

## Not verified

- Tray **Quit** clicked by hand. The plugin source confirms it kills the backend process group on Windows, and the automation attempts to open the tray menu failed, so it remains unchecked.
- Dockview split state by direct interaction; the build, the layout file and the window regression pass, but WebView2 localStorage was not inspected.
- A real AI provider call, live mode, and any real paper order.
- The 5 milestone-4 tests are expected failures, not green tests. They fail for the right reason today.
- Human review of `backend/rules.py`, replay fills, key handling, local API protection and the safety/trading-mode paths.

## Next

- planning.md section 17 now records the market-open harness and in-app numbers and keeps the `<= 16 ms` receipt-to-drawn target: in-app p95 12.9 ms meets it, one 18.3 ms max sample is over. Section 10.6 and build.md are updated with the 2026-12-07 results. Decide whether that lone max sample matters, then close 0b. Do not start milestone 4 before 0b is closed.
- Keep live mode off.

STOPPED at: 0b
Done: parser balance decision, 0b latency script, harness and in-app paper-stream measurements, stale `.env` auth fix, dev-only in-app latency log, planning/current_stage/build/README/todo updates, layout persistence, lint, GUI regression, milestone-4 API design and failing tests.
Not verified: tray Quit by hand, real AI, live mode, real paper order, second app instance with separate data folders.
Needs from me: decide whether the one 18.3 ms max sample matters and close 0b, then start milestone 4.
