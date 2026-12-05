# Current Stage

WORKING on milestone 2. The rule engine, fake broker and replay are implemented and tested. 0b is still open only because the real paper-stream latency measurement needs US market hours.

## Done

- Milestone 1 backend is FastAPI on `127.0.0.1` with a random port, per-start token and Host/Origin checks.
- Settings, bot state and Activity live in the backend data folder. First run and live mode start Paused; Halted survives restart.
- Safety limits are in code: buys above $500 are blocked, sells are never blocked by that limit, and the 2% daily-loss floor halts the bot.
- Pause, Resume and the kill switch are wired through the local API and the account bar. Halted resume needs explicit confirmation.
- The activity log is append-only and redacts key/secret/token/password fields before writing.
- Account bar reads cash and equity from the Alpaca paper account; mode comes from saved settings. No key or secret is returned to the UI.
- Rate limiter reserves half the 90%-of-cap budget for the bot, keeps research under the rest, and resets per minute. Plan defaults are Basic 200, Algo Trader Plus 10,000, Custom by cap.
- Single-instance plugin is registered; a second launch exits and focuses the first window. Tested with two `tdprt.exe` launches.
- The PyInstaller sidecar now starts `backend/main.py`. `/spike/config` and `/spike/stream` still serve the 0b chart.
- Added pinned `requirements.txt` / `requirements-dev.txt` and CI installs the dev set.
- 0a shell remains complete: Move to, Eject, close/return, tabs decision, layout restore/reset, Rust layout tests.
- The sidecar still loads `.env` from the app data folder passed by the shell; no user path is hard-coded.
- Milestone 2 adds pure rule evaluation in `backend/rules.py`: current price, 5-minute window average, 50% bar minimum, New York session guard, no lookahead.
- The fake broker fills buys at the next bar open, and replay trades once on a hand-written `examples/trigger_rule.json`.
- Replay never fills across a session gap; stock windows use only the current session's bars.

## Verified

- `python -m pytest -q`: 30 passed (8 new rule-engine/replay tests).
- `cargo test`: 4 passed; `cargo fmt --check` and `cargo check` pass.
- `npm run build`: pass.
- Sidecar smoke: health `true`, first state `paused`, resume `running`, settings saved as Algo Trader Plus with cap 10,000 and feed `all`, spike config returns SPY.
- Paper account smoke through the sidecar: `mode=paper`, `connected=true`, `cash=99851.14`, `equity=99984.76`, `detail=paper account`.
- Single-instance smoke: first app stayed alive, second exited within 10 s, only one `tdprt.exe` remained.
- Paper REST from the 0b spike: account `ACTIVE`; test-feed trade-to-receipt was `265-392 ms`; receipt-to-draw was `2.1-2.6 ms`.
- Stream limits: SIP `409`; second stream `406`; 30 symbols subscribed, 31st `405`.
- Credentials remain in local `.env` files only and are git-ignored.

## Remaining

- 0b real paper-market latency and final targets are still open until US market hours.
- Account bar has not had a fresh visual GUI smoke after the API wiring; the sidecar/API and production UI build are verified.
- Tray `Quit` remains manually verified only; process-group cleanup is still a known risk.
- Window sizes/positions and Dockview split state are still not persisted.
- No automated GUI regression test; cross-window tab dragging is not UIA-covered.
- No Settings-tab editor yet; the API and file are ready for milestone 3.
- `npm run lint` is not configured and `ruff` is not installed.
- `CLAUDE.md` still documents `uvicorn backend.main:app`, but the backend entrypoint is `python -m backend.main --token ...` because the app needs a token and random port.
- Milestone 2 supports only one-shot buy trigger rules; scan, chain, continuous and trailing-stop rules remain.
- A human review of `backend/rules.py` and the replay fill logic is still required before it is trusted.

## Next

Commit milestone 2 on `milestone-2-rule-engine` when asked. Then close 0b during market hours if possible, or start milestone 3 (parser and confirmation pipeline).
