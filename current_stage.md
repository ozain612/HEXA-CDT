# Current Stage

STOPPED at milestone 3. The parser, confirmation pipeline, AI provider settings, Rules/Rules (Raw) tabs and safety/trading-mode card are committed on branch `milestone-3-parser` (`63a0fee`, docs `80d6687`). A full release build is present and launches. Milestone 4 has not been started because 0b is still open. 0b was attempted on Saturday 2026-12-05; Alpaca reported the market closed, next open Monday 2026-12-07 09:30 ET.

## Done

- Milestone 2 is committed on `milestone-2-rule-engine` (`1c07bf7`): pure trigger engine, 5-minute window average, 50% bar minimum, New York session guard, no lookahead, fake broker and next-open replay.
- Fixes after milestone 2 are committed on `fixes-after-2` (`1611324`): backend entrypoint documented, saved plan drives the feed, `/spike/config` returns `feed`, and Basic/IEX defaults are tested.
- `backend/rules.py` now rejects unknown fields, requires the buy amount instead of guessing it, validates status/exit/position limits, and keeps the milestone-2 one-shot buy engine behaviour.
- `backend/parser.py` converts one sentence to one strict-schema rule, asks for missing amounts, rejects assets outside the asset box, ignores opinion text, and never saves during parse. "Balance" in a balance gate or buy size means cash; "account value", "total" and plain "balance" still ask.
- `backend/ai.py` supports OpenAI-style providers, OpenRouter/Groq presets, model listing, strict-schema -> JSON mode -> prompt-only test fallback, masked keys, and declarative JSON API definitions (HTTPS except localhost, no code).
- `backend/rules_store.py` writes rules atomically with a Windows retry; invalid Rules (Raw) leaves the old file untouched. Assets are stored in the asset box.
- `backend/connections.py` stores Alpaca keys locally, masked, and only allows changes while the bot is paused.
- Local APIs cover assets, rules CRUD/raw round-trip, parse/confirm, AI provider save/select/models/test, parser tests, API definition test, Alpaca keys, and trading mode.
- The Command box parses and confirms before saving. The Rules tab edits one changed line at a time and confirms before replacing the old rule. Rules (Raw) is read-only in the UI.
- The Settings tab has safety limits, Paper/Live opt-in, plan/request cap, Alpaca connection, AI provider/model/test/parser-tests, and the declarative API editor.
- "Each time" becomes `mode: continuous`; "one position at a time" becomes `max_open_positions: 1`.
- `.gitignore` now excludes `TDPRT-data/`, `secrets.json` and `providers.json`.
- The release sidecar was rebuilt from the current backend, fixing the missing Alpaca route (404 on an old sidecar).
- `backendFetch` now waits for `backend_info` and retries a refused connection, fixing the startup race behind "backend not ready" and the first "Failed to fetch" on Assets.

## Verified

- `python -m pytest -q`: 48 passed (2 deprecation warnings).
- `npm --prefix ui run build`: pass.
- `npm --prefix ui run tauri build`: pass; MSI and NSIS installers written, and the release exe launches standalone with its sidecar (assets API 200).
- Release sidecar verified after the rebuild: `/api/connections/alpaca`, `/api/assets`, `/api/ai/providers` and `/spike/config` return 200.
- 0b market check via Alpaca: `is_open=False` on 2026-12-05 10:02 ET; next open 2026-12-07 09:30 ET. No latency numbers were recorded.
- Golden parser set: 21 cases covering plan examples plus missing amount, opinion, cash balance gates/sizes, ambiguous balance/account value/total and asset outside the box.
- Mock AI server tests: model listing, bad key, empty model list, strict/JSON/prompt fallback, malformed output, declarative definition validation.
- API tests: parse/confirm/save, Rules (Raw) all-or-nothing, masked AI keys, paused-only Alpaca key changes, live-mode guards.
- No real AI provider call was made; parser tests use the mock caller.
- No desktop GUI smoke was run for the new Rules/Settings/Assets panels.
- Live mode was not switched on.

## Remaining

- Manual desktop smoke of the new panels, including Command confirm, Rules edit/update/re-arm/delete, model loading and a real provider test.
- 0b real paper-stream latency is still unmeasured; the market was closed when attempted. Retry at the next open on Monday 2026-12-07 09:30 ET.
- Human review is still required for key handling, local API protection and the safety/trading-mode paths.
- `npm run lint` is not configured and `ruff` is not installed.
- Window sizes/positions/Dockview split state are still not persisted.
- Tray Quit remains manually verified only.

## Next

Do not start milestone 4. Run 0b at the next US open: Monday 2026-12-07 09:30 ET. Record trade-to-receipt and receipt-to-draw, then set the targets in plan section 17.

STOPPED at: milestone 3
Done: parser, confirmation, Rules/Rules (Raw), Settings safety and trading mode, AI provider/API editor, tests, full release build.
Not verified: desktop GUI smoke, real AI call, live opt-in end-to-end, 0b market-hours latency.
Needs from me: a manual GUI smoke or permission to run it, and a market-open retry for 0b.
