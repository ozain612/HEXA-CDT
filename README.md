# Natural-Language Trading Rules Bot

Working name: **TDPRT**. This repository is an early scaffold; no trading functionality is implemented yet.

The project turns a plain-English trading instruction into a structured, human-readable rule. The rule is shown for confirmation, saved as JSON, and executed by a deterministic bot through the Alpaca API. The bot uses paper trading by default. AI is used only to parse sentences, never to place trades.

The app also includes two research tabs: Recommendations (assets in the news) and Asset analysis (a manual, no-AI comparison of three trading profiles).

## Status

Milestones 0a, 1, 2 and 3 are implemented on branch work (shell, backend skeleton, rule engine/replay, parser and confirmation pipeline). Window bounds and Dockview split state persist; `scripts/gui-regression.ps1` checks Eject, Move to and return on close.

Milestone 0b is partly done: `scripts/measure-latency.mjs` and a 15-minute SPY paper-stream run completed on 2026-12-07 (harness, not the Tauri window). An in-app run on the real Tauri Assets chart also completed the same day (391 s, 251 trades; see `latency-0b-results.txt`). A stale `.env` that overrode the saved Settings key was the cause of the earlier 0-trade chart; it is backed up as `.env.stale-2026-12-07.bak`. Milestone 4 is not started; only the execution API note and expected-failure tests exist (`docs/milestone-4-execution.md`, `tests/test_execution.py`).

No real orders are placed yet. Paper trading remains the default and live trading stays off.

## Safety

**This is not financial advice. Use at your own risk.**

- Paper trading is the default.
- Live trading requires a saved live key, a typed confirmation and saved safety limits.
- AI output is schema-validated and never trusted.
- There is no AI in the trading loop or in the Asset analysis tab.
- The bot fails safe: when something is wrong it does less, never more.
- Keys are stored by the backend, shown masked and never returned to the UI.

## Data, privacy and plan limits

- The rule sentences you type are sent to the AI provider you choose in Settings. Rules should never contain account numbers or API keys.
- Settings, keys, the Activity log and the bar cache live in the user's AppData folder, not in this repository.
- The default Alpaca plan is **Basic (free)**, which provides IEX-only streaming data. Prices may differ from the full market. Users on a paid Alpaca plan set that plan in Settings.
- The paid-plan path has not been tested on a real paid Alpaca account.
- Paper trading is the first target. Live mode is opt-in and remains behind the safety gates above.

## Built mostly with Claude Code

Most of this project is written with the help of Claude Code. The plan, repository and review process are set up for milestone-by-milestone work, with tests for money-handling code and a human review of safety-critical files.

## Contributing

Contributors using Claude Code should install the ponytail plugin:

```text
/plugin marketplace add DietrichGebert/ponytail
/plugin install ponytail@ponytail
```

AI-written pull requests are welcome, but they must pass the same tests and review. Do not weaken validation, safety checks or tests to make a change smaller.

## Layout

- `bot/` - separate trading process; never imports `research/`
- `backend/` - FastAPI state and API layer
- `ui/` - React + TypeScript desktop UI
- `research/` - Recommendations and Asset analysis module
- `tests/` - automated tests
- `docs/` - project notes and debt ledger

## License

MIT. See `LICENSE`.
