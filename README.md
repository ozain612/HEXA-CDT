# Natural-Language Trading Rules Bot

Working name: **TDPRT**. This repository is an early scaffold; no trading functionality is implemented yet.

The project turns a plain-English trading instruction into a structured, human-readable rule. The rule is shown for confirmation, saved as JSON, and executed by a deterministic bot through the Alpaca API. The bot uses paper trading by default. AI is used only to parse sentences, never to place trades.

The app also includes two research tabs: Recommendations (assets in the news) and Asset analysis (a manual, no-AI comparison of three trading profiles).

## Status

Milestone 0a (the Windows desktop-shell spike) is implemented. The Tauri shell uses an SSMS-style layout: a persistent account bar, an always-visible left menu, a Dockview work area and a Command box pinned top right. `Rules` and `Activity` open by default; the left menu opens the seven sub windows. **Eject**, **Move to** or dragging a tab outside the window moves one sub window into a real extra window, and the Command box can be ejected on its own; closing that window returns its contents to the main window. Tabs, command width and menu state are saved, restored and can be reset. The bundled Python backend starts with the app and is protected by a loopback-only token. No trading functionality is implemented yet.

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
