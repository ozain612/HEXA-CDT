# Current Stage

STOPPED at: 0b. The US market is closed (weekend), so the real paper-stream latency measurement cannot run. Milestone 1 is not started.

## Done

- 0a shell is complete: SSMS-style main window, pinned Command box, seven sub windows, left menu, account bar, status line, layout restore/reset, bundled sidecar and token/Host/Origin protection.
- Sub windows are tabs/splits inside each native window (Dockview), not floating panels. The decision is recorded in `planning.md` section 17 and `ui.md` section 11.
- **Move to** is on every sub window except Command. Eject, Move to, drag-out and close/return all use the same layout path.
- Layout logic now has Rust unit tests for the one-window rule: moves, closes, empty extra windows and duplicate entries in a loaded layout.
- 0b spike added `lightweight-charts` and `alpaca-py`, with license/attribution notes in `THIRD_PARTY_NOTICES`.
- Backend spike serves `/spike/config` and `/spike/stream` (SSE). It returns only booleans/status, never key or secret values.
- Alpaca paper account is active, and the Alpaca stream authenticates on the test feed.
- The sidecar loads local credentials from the app data `.env` file passed by the shell, so no user path is hard-coded.
- Assets shows a live candlestick chart built from trades, with source/symbol/trade count and both latency numbers.
- If credentials are missing, the spike falls back to a simulated stream and says so.
- A temporary `launcher.exe` sits beside the debug `tdprt.exe` and starts it from its own folder; it is uncommitted build output.

## Verified

- `cargo test`: 4 passed (layout move/close/duplicate cases).
- `cargo fmt --check`, `cargo check`: pass.
- `npm run build`: pass.
- `python -m pytest -q`: 7 passed.
- Paper REST: account `ACTIVE`, paper mode `true`; market clock closed during this spike.
- Alpaca test feed through the backend: `source=alpaca`, trades received, trade time to receipt `266-392 ms` in the backend probe and `265 ms` in the GUI smoke.
- GUI smoke: Assets chart showed `Source: alpaca`, `Symbol: FAKEPACA`, `Trades: 3-4`, `Trade-to-receipt: 265-289 ms`, `Receipt-to-draw: 2.1-2.6 ms`.
- Credentials stay in the local `.env` files only (repo `.env` is git-ignored; runtime copy is under `%APPDATA%\com.tdprt.desktop\.env`).
- `launcher.exe` smoke started `tdprt.exe` from the same folder; the test processes were stopped after the check.
- Stream limits: SIP returned `409 insufficient subscription`; a second stream on the same keys returned `406 connection limit exceeded`; 30 symbols subscribed and 31 returned `405 symbol limit exceeded`.
- Two app instances both ran; one received test-feed trades and the other stayed at 0 with the connection limit. Separate data folders were not achieved because the shell uses one fixed app data folder.

## Remaining

- Re-measure both latency numbers on the real paper market stream during market hours; the 0b "Done when" line is not met yet.
- Set final latency targets in plan section 17 from that paper-stream measurement.
- Separate-data-folder behavior for a second app instance is not verified; both instances shared the fixed app data folder.
- Tray `Quit` remains manually verified only; the process-group cleanup issue is still a known risk.
- Window sizes/positions and Dockview split state are still not persisted.
- No automated GUI regression test is committed; cross-window tab dragging is not UIA-covered.
- The 0a shell completion and 0b spike changes are still uncommitted and mixed on `main`; the milestone branch split and commits are pending.
- `npm run lint` is not configured and `ruff` is not installed.

## Next

Do not start milestone 1 until 0b is closed, per `todo.md`. On the next US market session, run the spike against the paper stream, record both latency numbers, set the final targets, and close 0b. Then split the uncommitted work into the 0a and 0b milestone branches, commit each, and start milestone 1.
