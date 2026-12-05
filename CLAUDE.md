# Project Instructions

## Architecture

- The bot is its own process.
- The backend (FastAPI) holds all state.
- The UI is React + TypeScript in a native desktop shell.
- Research tabs are a separate module.
- The bot never imports research code, and Asset analysis never uses AI.

## Project root

All project files live in this repository. Create files only inside it. Use `pathlib` and paths relative to the repository root. Never hard-code a user's absolute path in committed code, tests or docs.

## Commands

These are the intended entry points; the scaffolds are added in milestones 1 and later.

- Tests: `python -m pytest`
- Backend: `python -m backend.main --token <token>` (random loopback port; prints `PORT=<port>`)
- UI: `npm --prefix ui run dev`
- Bot: `python -m bot.main`
- Lint: `python -m ruff check .` and `npm --prefix ui run lint`

## Hard rules

- **No AI in the trading loop**, and none in the Asset analysis tab. The bot never imports research code. AI output is always schema-validated and never trusted.
- **Every order has a unique client order ID**, and status is saved immediately. Retries reuse the same ID.
- **A sell never exceeds what its own rule bought** (except an explicit whole-position rule). A sell is capped to the quantity available.
- **Keys are never committed, logged, or sent back to the UI.** The backend stores them and shows them masked.
- **Paper by default.** Live needs: saved live key, typed `LIVE` in the confirmation dialog, saved safety limits. The bot starts Paused in live mode.
- **The bot fails safe:** when something is wrong it does less, never more.
- **Backend binds to `127.0.0.1` on a random port, with a per-start secret token.** Wrong Origin or Host is rejected.
- **A human reads the safety-critical code** before it is trusted, even when tests pass.

## Ponytail

Ponytail is active on every run. It never overrides the hard rules, tests, validation or safety checks. No `ponytail:` shortcut stays in a safety-critical file.

Mark every shortcut with a `ponytail:` comment naming its upgrade path.

## Safety-critical files

Order placement, safety limits, kill switch, key handling, local API protection and reconciliation.

## Dependencies

Ask before adding a dependency. Check the license, check that it exists and is maintained, and add it to `THIRD_PARTY_NOTICES`.

Tests for money-handling code are written before or together with the code and are never cut to save lines.
