# build.md: Build Guide for Claude Code

**Project:** Hexa CDT (Compiled Declarative Trading; Alpaca, paper first, Windows first).
**Spec:** `planning.md` (the planning_3 version). This file says *how and in what order* to build it. `planning.md` says *what* to build. If the two disagree, `planning.md` wins, then fix this file.

---

## 0. How to use this file

1. Work **one milestone at a time**, in order. One branch per milestone (`m03-parser`, `m06-rule-types`, ...).
2. Every session starts with the **Run Template** (section 3). No exceptions.
3. A milestone is finished only when every box in its checklist is ticked **and** its "Done when" line is true **and** its tests pass.
4. Tick boxes in this file as you go and commit the change with the milestone.
5. Never start milestone N+1 on a failing milestone N. Never start milestone 6 before the paper-test gate (section 6).

---

## 0.1 Project location

**All project files live in `TDPRT`.** This folder is the repository root. Nothing for this project is created outside it, except the app's own data folder (see below).

- [ ] Open the terminal in the project root before starting Claude Code: `cd TDPRT`, then `claude`.
- [ ] `planning.md`, `build.md`, `CLAUDE.md`, `README.md`, `LICENSE`, `.gitignore`, `.env.example` and `THIRD_PARTY_NOTICES` sit directly in `TDPRT\`.
- [ ] Code folders sit inside it: `TDPRT\bot\`, `TDPRT\backend\`, `TDPRT\research\`, `TDPRT\ui\`, `TDPRT\tests\`, `TDPRT\docs\`.
- [ ] Use `pathlib` for every path in code. Never hard-code an absolute user path such as `C:\Users\<user>\...` in source files, tests or docs that get committed (it would break for other users and leak your Windows username). Use paths relative to the repo root.
- [ ] **Keys and runtime data stay out of this folder.** Per the plan (10.5), settings, the Alpaca and AI keys, the Activity log and the bar cache live in the user's AppData folder (via `platformdirs`), not in `TDPRT\`. Only a `.env` file, if you ever use one, would sit in the project folder, and it must be git-ignored.
- [ ] **Check whether `Videos` is synced by OneDrive.** If it is, anything inside `TDPRT\` (including a `.env`, `node_modules`, `target\` and build output) is uploaded to the cloud and can bloat or slow the sync. Either exclude `TDPRT` from OneDrive sync, or keep keys strictly in AppData and never create a `.env` here.
- [ ] Keep the full path short and free of spaces. Windows path-length limits can break `node_modules` and the Tauri build in deep folders. If a build fails with a path-too-long error, enable long paths in Windows or move the repo closer to the drive root.
- [ ] Existing files already in `TDPRT\` (such as `planning.md`) are read first, never overwritten. Ask before replacing anything.

---

## 1. Ponytail protocol (applies to EVERY run)

Ponytail is a Claude Code plugin that pushes the agent toward the smallest code that does the job (a "YAGNI ladder", with `lite` / `full` / `ultra` intensity levels). Every shortcut it takes is marked in the code with a `ponytail:` comment naming its upgrade path. It ships these commands: `/ponytail`, `/ponytail-review`, `/ponytail-audit`, `/ponytail-debt`, `/ponytail-gain`, `/ponytail-help`.

### 1.1 One-time install (send as two separate prompts)

```
/plugin marketplace add DietrichGebert/ponytail
```
```
/plugin install ponytail@ponytail
```

- Node.js must be on the PATH (the plugin runs two small Node lifecycle hooks). On Windows, check with `node --version` in the same shell Claude Code uses.
- Start a **new session** after installing.
- Run `/ponytail-help` once and read the command list. Confirm what `lite`, `full` and `ultra` do in the installed version before relying on the level policy below.

- [ ] Plugin installed
- [ ] `node --version` works in the Claude Code shell
- [ ] `/ponytail-help` runs
- [ ] Install line added to the README "Contributing" section so other contributors use it too

### 1.2 Preflight, at the start of every session

- [ ] The `[PONYTAIL]` status badge is visible (the plugin's always-on mode is active). If it is missing, stop. Fix the install before writing any code.
- [ ] Set the level for this milestone with `/ponytail <level>` (policy in 1.3).
- [ ] Tell Claude in the first prompt that ponytail is active for the whole session (the Run Template does this).

### 1.3 Level policy (a suggestion; adjust after `/ponytail-help`)

| Work | Level | Why |
|---|---|---|
| Money and safety paths: order placement, client order IDs, ownership and sell caps, safety limits, kill switch, key handling, local API protection, reconciliation | `lite` | The least trimming where a shortcut can lose money or leak a key |
| Rule engine, parser pipeline, state store, rate limiter | `full` | Normal default |
| UI scaffolding, settings cards, tab layouts, research tabs, docs | `full`, or `ultra` for plain scaffolding | Shortcuts here are cheap to upgrade later |

### 1.4 Ponytail never overrides the spec

Ponytail makes the agent skip things that "aren't needed yet". This project has things that are **always** needed. These are never shortcuts, at any level:

- [ ] The hard rules in section 2.
- [ ] Every safety item in `planning.md` sections 8, 8.1, 8.2 and 13.
- [ ] Tests for money-handling code (section 14 of the plan). Tests are never cut to save lines.
- [ ] Schema validation of all AI output, the confirmation step, the asset-box restriction.
- [ ] Anything a "Done when" line names.

If ponytail suggests a shortcut inside a safety-critical file, the answer is no, and the file's `ponytail:` comment (if any) must be removed or the code upgraded before merge.

### 1.5 End of every run

- [ ] `/ponytail-review` on the diff. Fix anything flagged as real bloat. Reject anything flagged that is a spec requirement.
- [ ] `grep -rn "ponytail:" .` to list the shortcuts taken this run. For each one, decide: **keep** (cheap and safe), **upgrade now**, or **log as debt**.
- [ ] `/ponytail-debt` to collect the deferred shortcuts into a ledger. Save the output as `docs/ponytail-debt.md` and commit it.
- [ ] **No `ponytail:` shortcut may remain in a safety-critical file** (list in 1.3, `lite` row) when the milestone is merged.
- [ ] Optional: `/ponytail-gain` to see what the run saved. Informational only.

### 1.6 Every few milestones

- [ ] `/ponytail-audit` on the whole repo after milestones 3, 7 and 11. Compare against the debt ledger. Pay down debt before it piles up.

---

## 2. Hard rules (also copied into `CLAUDE.md`)

- [ ] **No AI in the trading loop**, and none in the Asset analysis tab. The bot never imports research code. AI output is always schema-validated and never trusted.
- [ ] **Every order has a unique client order ID**, and status is saved immediately. Retries reuse the same ID.
- [ ] **A sell never exceeds what its own rule bought** (except an explicit whole-position rule). A sell is capped to the quantity available.
- [ ] **Keys are never committed, logged, or sent back to the UI.** The backend stores them and shows them masked.
- [ ] **Paper by default.** Live needs: saved live key, typed `LIVE` in the confirmation dialog, saved safety limits. The bot starts Paused in live mode.
- [ ] **The bot fails safe:** when something is wrong it does less, never more.
- [ ] **Backend binds to `127.0.0.1` on a random port, with a per-start secret token.** Wrong Origin or Host is rejected.
- [ ] **A human reads the safety-critical code** before it is trusted, even when tests pass.

---

## 3. Run Template (paste at the start of every session)

```
You are working on milestone <N> of build.md in this repo (project root: TDPRT; create files only inside it).

Before writing any code:
1. Read CLAUDE.md, build.md (milestone <N> only) and the planning.md sections it lists.
2. Confirm ponytail is active (the [PONYTAIL] badge) and set the level to <lite|full|ultra> with /ponytail <level>.
3. Summarize the plan for this milestone in under 10 lines and wait for my OK.

While coding:
- Write the tests for money-handling code first or together with the code.
- Follow the hard rules in CLAUDE.md. Ponytail never overrides them, and never removes tests, validation or safety checks.
- Mark every shortcut with a "ponytail:" comment naming its upgrade path.
- Small commits. Stay on this milestone's branch.

At the end:
- Run the full test suite and show the result.
- Run /ponytail-review and /ponytail-debt, and show me the output.
- List which "Done when" conditions are true, and which are not.
- Do not merge. Wait for my review.
```

---

## 4. Repository setup (before milestone 0a)

Do these first, in this order.

- [ ] In `TDPRT`: `git init`, then create `.gitignore` **before the first commit**: local settings file, `.env`, app data folder, bar cache, `node_modules`, `target/`, `dist/`, Python caches and venvs. Keys that reach git history must be treated as compromised.
- [ ] Add `planning.md` (planning_3 version) to the repo root.
- [ ] Add this `build.md` to the repo root.
- [ ] `LICENSE` (MIT).
- [ ] `.env.example` (committed; no real values).
- [ ] `README.md` skeleton: what it is, **"not financial advice, use at your own risk"**, "built mostly with Claude Code", the data and privacy notes (rule sentences go to the AI provider you choose), the Basic-plan caveat (IEX-only data).
- [ ] `THIRD_PARTY_NOTICES` (empty list to start; add each dependency with its license as it is added).
- [ ] **`CLAUDE.md`** (see 4.1).
- [ ] Install ponytail (section 1.1).
- [ ] CI skeleton: run tests on **Windows** (`pathlib`, time zone and file-lock problems show up early).
- [ ] Directory layout inside `TDPRT\`: `bot/` (separate process, never imports `research/`), `backend/`, `research/`, `ui/`, `tests/`, `docs/`.
- [ ] First commit.

### 4.1 `CLAUDE.md` contents

- [ ] Architecture in five lines: bot is its own process; backend (FastAPI) holds all state; UI is React + TypeScript in a native shell; research tabs are a separate module; bot never imports research code.
- [ ] Project root: `TDPRT`. All files are created inside it. No absolute user paths in committed code.
- [ ] Commands: run tests, run backend, run UI, run bot, lint.
- [ ] The hard rules from section 2, word for word.
- [ ] The ponytail rule: "Ponytail is active on every run. It never overrides the hard rules, tests, validation or safety checks. No `ponytail:` shortcut stays in a safety-critical file."
- [ ] Safety-critical file list (order placement, safety limits, kill switch, key handling, local API protection, reconciliation).
- [ ] "Ask before adding a dependency. Check license, check it exists and is maintained, add it to `THIRD_PARTY_NOTICES`."

---

## 5. Milestones

Spec references use `planning.md` section numbers.

### Stage A: prove the base

#### 0a. Shell spike (Windows)
**Read:** 10.5, 11. **Level:** `ultra` (a spike is throwaway).
- [x] Native window with SSMS-style layout: account bar, left menu, Dockview sub windows, pinned Command box and status line, Tauri first.
- [x] `Rules` and `Activity` open by default; the left menu opens or focuses the seven sub windows.
- [x] Eject, Move to and drag-out move one sub window into a **real native window**; the Command box can be ejected on its own; closing that window restores it to the main window.
- [x] Tabs, command width and menu state are saved, restored at startup, and can be reset; only one copy of each sub window can exist.
- [x] Python backend bundled as a program (PyInstaller sidecar), started and stopped with the app.
- [x] Local token protection working (127.0.0.1, random port, secret token, Origin/Host check).
- [x] Electron was not needed; Pywebview remains an unchecked option.
- [x] Tray behavior sketched (close window hides, bot keeps running).
- **Done when:** a sub window can be ejected into a real window and returns when that window closes, the bundled backend starts and stops with the app, and the shell choice is written down in plan section 17.

#### 0b. Data spike
**Read:** 10.1, 10.6, 11.3, 9 (license). **Level:** `ultra`.
- [x] Alpaca paper connection works (`alpaca-py`): paper account is active and the stream authenticates on Alpaca's test feed.
- [x] Lightweight Charts showing live updates from the paper stream (forming candle built from trades). Verified in the real app during US market hours on 2026-12-07: 251 SPY trades over 391 s.
- [x] Both latency numbers measured and recorded on the SPY paper stream in market hours: harness trade time to receipt min 63 / median 73 / p95 212 / max 1030 ms, receipt to drawn min 0.4 / median 1.4 / p95 9.3 / max 50.4 ms; in-app trade time to receipt min 71 / median 77 / p95 168 / max 2324 ms, receipt to drawn min 0.4 / median 1.8 / p95 12.9 / max 18.3 ms (`latency-0b-results.txt`).
- [x] Lightweight Charts license and attribution requirements checked and noted in `THIRD_PARTY_NOTICES`.
- **Done when:** a live chart updates from the paper stream, the two latency numbers are recorded, and the latency targets in plan section 17 are set from them. Met on 2026-12-07; section 17 target is receipt-to-drawn `<= 16 ms` (in-app p95 12.9 ms meets it, one 18.3 ms max sample over).

#### 1. Backend skeleton
**Read:** 8.1, 8.2, 10.3, 11.2, 11.4. **Level:** `lite` for safety limits, bot state and the limiter; `full` for the rest.
- [x] FastAPI app, state store, settings file (git-ignored), optional `.env` override.
- [x] Key storage: stored by backend, masked on read, never returned.
- [x] Safety limits: max order size, max daily loss (placeholders $500 and 2%).
- [x] Bot state machine: Running / Paused / Halted, saved, survives restart. First run and live mode start Paused.
- [~] Kill switch behavior per 8.2 (cancel unfilled BUYs, keep protective sells, sell nothing, go Halted). (Halt and the "never sells" test are built; cancelling an unfilled BUY at the broker is deferred with sells to a later milestone.)
- [x] Activity log store (append-only; never logs keys, secrets or the token).
- [x] Account bar endpoint (Cash, Total equity, PAPER/LIVE badge).
- [x] One rate limiter in the backend (about 90% of the cap, 50% reserved for the bot). Plan setting: Basic / Algo Trader Plus / Custom.
- [x] Tests: pause/resume/halt, persistence across restart, limiter holds under the cap, kill switch never sells.
- **Done when:** the bot can be paused, resumed and halted, the state survives a restart, and the limiter holds calls under the cap in a test. **Met** (milestone 1, `c34f283`).

### Stage B: a working bot on paper

#### 2. Rule engine, fake broker, replay mode
**Read:** 5.1, 5.7, 5.8, 6, 7, 14. **Level:** `lite` (this is the core).
- [x] Rule engine as pure functions (window average, conditions, state changes).
- [x] Price definitions per 5.8: current price = latest trade, else last 1-minute bar close; window inside one session; at least 50% of expected bars, else "not enough data".
- [x] Fake broker with the same interface as the real one.
- [x] Replay mode: historical bars, simulated clock, fake broker.
- [x] One single-asset trigger rule written by hand as JSON (no AI yet).
- [~] Ownership tracking per rule ID. Sell cap to available quantity. (Buy-only until sells arrive in milestone 6; the cap has no sell path to test yet.)
- [x] Unique client order ID per order; status saved immediately. (Delivered in milestone 4.)
- [x] Tests: fixed-bar examples, not enough data, window crossing a session boundary, **no bar from the future is ever used**.
- **Done when:** a replay gives the expected trades on a fixed example, and no rule ever uses a bar from its own future. **Met** (milestone 2, `1c07bf7`).

#### 3. Parser and confirmation pipeline
**Read:** 2, 3, 8, 10.2, 10.4, 11, 11.1, 14. **Level:** `full`; `lite` for the schema validator and the live-mode opt-in.
- [x] Parser interface: sentence in, validated rule out. Strict schema validation; AI output never trusted.
- [x] Provider settings: OpenRouter and Groq presets, Custom (base URL + key), Load models, Test button (strict schema / JSON mode / prompt only), `parsed_by` stored on each rule.
- [x] Parser rules: ask when a required field is missing (never guess an amount), ignore opinion sentences, ask on ambiguous "balance" / "account value", show ambiguous wording as an interpretation.
- [x] Two rule files: Rules (Raw) JSON for the bot, Rules text for the user. Unique IDs in both; delete by ID.
- [x] Rules (Raw) written all-or-nothing (temp file, then swap; short retry on Windows).
- [x] Sub windows: Rules, Rules (Raw), Settings (connections list, model menu, test buttons); pinned Command box with the confirmation step.
- [x] Safety and trading mode card with the live opt-in.
- [x] Golden test file: every example in the plan plus the bad cases (missing amount, opinion, ambiguous balance, asset not in box). AI mocked in CI. Mock OpenAI-style server for the model list and mode fallbacks.
- [x] "each time" parses as continuous, "one position at a time" parses as `max_open_positions: 1`.
- **Done when:** a sentence becomes a confirmed, saved rule; the golden test set parses as expected; "each time" and "one position at a time" parse as decided in 5.5; live mode cannot be switched on without the saved key, the typed word and the saved limits. **Met** (milestone 3, `63a0fee`, docs `80d6687`; golden set is 21 cases).

> Run `/ponytail-audit` here (section 1.6).

#### 4. One-shot execution
**Read:** 7, 7.1, 7.2, 11.4, 13. **Level:** `lite` for order logic.
- [x] Executed state (red), re-arm button, delete ("-"), edit with unsaved marker.
- [~] BUY / SELL labels (text, not color alone); failed (orange), Waiting (amber), Running (green), Stopped (grey). (BUY/SELL are text; failed is orange, running is green, paused is grey, halted is red. The engine has no waiting/running rule state yet, so no amber Waiting chip.)
- [~] Re-arm rules: record kept in Activity; BUY re-arm while held asks for confirmation; SELL re-arm when nothing held shows "Nothing held, nothing to arm". (Activity record and the BUY-held confirmation are built and verified against the paper account. The SELL check is deferred: the rule engine only accepts BUY until milestone 6.)
- [x] Activity tab with filters, History link per rule, export.
- [x] Bot reads current price by **REST polling** within the request cap until milestone 5. (Now the shared stream; moved into milestone 4.)
- [x] Error handling: retry with the same client order ID; rejected orders become failed; reconciliation on restart before evaluating anything.
- [x] Tests: crash between "order sent" and "status saved" never buys twice; max order size blocks a buy and never a sell. (`scripts/crash_test.py` hard-kills the bot at ten points; reconcile never re-sends, only a running `execute()` resubmits with the same ID.)
- **Done when:** a rule places a paper order once, shows red, and its history is visible in Activity. **Met 2026-12-07:** NVDA `r_0001` filled once (0.038203004 shares at $130.618), the rule is red, and Activity has `order sent` / `order filled`.

#### 5. Asset box and live data
**Read:** 4, 10.1, 10.6, 11.3. **Level:** `full`.
- [x] Asset box: symbol + asset class, validated against Alpaca's tradable list. Phase 1: stocks and ETFs. (Stocks/ETFs check `get_asset` when a key is saved; crypto is removed to a later milestone.)
- [x] Assets tab rows (price, quantity, average buy, value, unrealized P/L, today's change) and lazy preview charts.
- [~] One shared WebSocket stream; backend pushes to every window over a local WebSocket (same token). (The upstream is one shared Alpaca stream; windows use SSE for the spike and a 3-second poll for the Assets rows. Transport is SSE, not a local WebSocket.)
- [ ] Symbol priority: active rules, open positions, open charts, Assets rows. REST polling labeled "delayed" beyond the plan's symbol limit. (Not built; the 30-symbol Basic limit is not reached.)
- [x] Data-age indicator; "no recent trades" for quiet stocks; stale banner when the stream is down.
- [x] Reconnect with backoff; gap filled from REST bars.
- [x] Bot's current price switches from polling to the shared stream.
- [x] Tests: replayed trades through the candle builder (`ui/tests/candle.test.ts`); dropped connection filled without a hole.
- **Done when:** rows update live, a stale or dropped stream shows its banner, and the stream falls back to REST bars without a gap. **Met 2026-12-07 (code):** rows refresh every three seconds from the shared stream with a delayed snapshot fallback; the Assets banner shows non-live modes and each row shows age/quiet/no trades; gap fill is tested.

---

## 6. PAPER-TEST GATE (do not skip)

Before milestone 6, run milestones 0 to 5 on **paper for about a week**.

- [ ] Bot left running through several sessions, including a restart and a sleep/wake.
- [ ] Activity log read daily. Every unexplained entry understood.
- [ ] `python scripts\gate_check.py --since <first day>` before each daily row; all seven checks pass (`docs/paper-gate.md`).
- [ ] `python scripts\crash_test.py` at the start and after any bot change; every hard-kill run passes.
- [ ] No duplicate orders, no oversells, no stuck Waiting states without a reason.
- [ ] Kill switch tested live on paper.
- [ ] Safety defaults reviewed (max order size, daily loss, close cutoff) and recorded in plan section 17.
- [ ] Safety-critical files read line by line by the owner.
- [ ] Bugs found are fixed **with a test first**.

Do not start the larger rule types on top of an unproven base.

**Ready 2026-12-08:** `scripts/gate_check.py` (7 checks, exit 0/1/2), `scripts/crash_test.py` (10 hard kills against a fake broker), `docs/paper-gate.md` (runbook) and `docs/paper-gate-log.md` (one row per trading day). Reconcile no longer re-sends an order the broker never got; every `order sent` records the quote age (`8c05e47`).

**Resolved before this gate (2026-12-07):**

- **Account-poll failure:** if account data (cash/equity) is unavailable or older than 90 seconds, the bot blocks BUYS and never blocks SELLS. The rule shows "waiting: account data unavailable" and resumes by itself when fresh data returns. It does not set Halted. Daily-loss halting is unchanged when the poll works.
- **Crypto:** removed from the asset box UI; the parser and the assets API reject crypto with "crypto is not supported yet". Crypto becomes a later milestone.

---

### Stage C: the full rule set

#### 6. More rule types
**Read:** 5.2, 5.4, 5.6, 5.7. **Level:** `lite` for sell logic; `full` otherwise.
- [ ] Scan rule (expanded to one line per stock; per-stock one-shot).
- [ ] Trailing stop (prefer Alpaca's native trailing stop order).
- [ ] Stop loss and profit target as linked SELL lines created after the buy fills; use native bracket/OCO when both exist.
- [ ] Time exit (exchange time, America/New_York, shown in local time; "before the close" rejected for crypto).
- [ ] Hold-time exit with close cutoff (default 10 minutes); no buy after the cutoff; "too late in the session" Waiting reason.
- [ ] Partial fills: linked sells created for the filled quantity only.
- [ ] Tests: a fixed-data replay example for **each** type with its expected trades.
- **Done when:** each type has a fixed-data replay example with its expected trades.

#### 7. Chained rotation and continuous rules
**Read:** 5.3, 5.5, 5.7, 16.7. **Level:** `lite`.
- [ ] Rotation chain: sell, then buy the biggest gainer using the actual sale proceeds, then stop loss created after the buy fills. Chain ends after the stop loss; re-arm button on the first line.
- [ ] Continuous rules: Running / Waiting / Stopped; balance gates on **cash**; resume only at the start balance; per-buy percentage of current cash; minimum order size check.
- [ ] Position limit `max_open_positions`; confirmation screen warns when it is missing on a continuous buy rule.
- [ ] "Sells only what this rule bought" shown on the confirmation screen; whole-position sells marked explicitly.
- [ ] One order per asset per scan: sell before buy, then lower rule ID.
- [ ] Overlap warning on confirmation.
- [ ] Tests: a continuous rule with the limit never holds two positions; ownership prevents cross-rule sells.
- **Done when:** a continuous rule with the limit never holds two positions, and the bot's trades match the analysis trades on the same bars.

> Run `/ponytail-audit` here.

#### 8. Full chart and release basics
**Read:** 11.3, 9, 10.3. **Level:** `full`.
- [ ] Live candle building with official-bar-wins correction.
- [ ] Buy/sell markers, rule level lines (trigger, stop, trailing), shaded 10-to-5-minute window.
- [ ] Request usage meter.
- [ ] Error-handling hardening against every bullet in plan section 13.
- [ ] README complete: disclaimer, Claude Code disclosure, Basic-plan caveat, "paid path not tested on a real paid account", SmartScreen note.
- [ ] `THIRD_PARTY_NOTICES` complete; in-app attribution where a license requires it.
- **Done when:** the candle tests in plan section 14 pass and the README is complete, including the "not financial advice" notice and the paid-plan caveat.

### Stage D: research tabs

Milestones 9 to 15 need replay mode and the parser. The suggestion sentences (12) also need the hold-time exit and continuous rules. **The research module never imports the AI module in Asset analysis, and the bot never imports the research module.** Add a test for each.

#### 9. Research data layer
- [ ] Bar cache on disk with a size limit.
- [ ] Real call to find how many earlier days of 1-minute bars the plan returns.
- [ ] Computed facts; Asset analysis top strip (overview, benchmark SPY, data quality badge).
- **Done when:** the available history is recorded in plan section 17 and unavailable ranges are greyed out with the reason.

#### 10. News module
- [ ] `NewsSource` interface; Alpaca News (Benzinga) adapter first.
- [ ] Settings: Alpaca News, Marketaux, RSS presets, **Add custom source** via the API editor (declarative JSON definition, never code; HTTPS only, timeouts, size cap, rate limiter).
- [ ] Per-source on/off, Test, daily cap; merge and dedupe; every item shows its source.
- **Done when:** one real call confirms whether Alpaca News is included on the user's plan, items from several sources are merged without duplicates, and every item shows its source.

#### 11. Recommendations tab
- [ ] Ranking in code (news count, recency, price and volume move); formula in the README.
- [ ] Symbols only from fetched news, validated against Alpaca's tradable list.
- [ ] AI writes only the short summary; headlines are data, not instructions; works with no AI provider (headlines only).
- [ ] Only actions: **Analyze** and **Add to asset box**. "In the news is not a reason to buy" notice.
- **Done when:** it ranks assets from the news, shows sources on every row, works with no AI provider set, and its only action is Add to asset box.

> Run `/ponytail-audit` here.

#### 12. Asset analysis engine (one stock, range 1 week)
- [ ] Three profiles (Safest 60 min / 1%, Medium 30 min / 0.5%, Risky 5 min / 0.3%), values in one settings file.
- [ ] Scoring per 16.2.3: next-bar open fill, slippage 0.05%, one trade at a time, skipped entries counted, no lookahead.
- [ ] Profile table showing **profit count and net result side by side**, plus worst drop, skipped entries, "too few trades to trust" (below 10).
- [ ] Chart markers, trade list, suggestion sentences from fixed templates with Copy. Every template added to the parser golden set.
- [ ] Background job with progress, cancel, caching; one job at a time.
- **Done when:** the scoring tests pass, the net result is shown as prominently as the profit count, a running analysis can be cancelled, and a repeat run uses the cache.

#### 13. Other ranges
- [ ] 1 day and 1 month on the same job path; consistency check (first half vs second half).
- **Done when:** both ranges run through the same job path, the consistency check flags a profile whose two halves disagree, and results below the minimum trade count are labeled.

#### 14. Several stocks and the review panel
- [ ] List or whole asset box in one run, with a stock-count limit.
- [ ] Review panel in the Command box: profile, noise, data, overlap, fixed-level, spend, minimum order checks. Never blocks saving.
- **Done when:** the stock-count limit and the one-job-at-a-time rule hold, and the panel never blocks saving.

#### 15. Later additions
Each is its own small milestone, chosen after using the tab: behavior profile, news timeline, own settings, exit calibrator, journal, analyst ratings.

### Stage E: later

#### 16. Phase 2 and 3
- [ ] Options (contracts, strikes, expiries), indicators, drawing tools, comparison, export.
- [ ] macOS and Linux added one at a time, each with its own CI job and bundled backend.

---

## 7. Release checklist (before the first public tag)

- [ ] Whole `planning.md` section 13 error list covered by tests.
- [ ] Paper soak test completed; live opt-in only then offered.
- [ ] Live-mode checks: cannot be enabled without key, typed `LIVE` and saved limits; starts Paused after every restart.
- [ ] No secret anywhere in git history (`git log -p` search for key patterns).
- [ ] `THIRD_PARTY_NOTICES` and in-app attributions complete.
- [ ] Installer builds; SmartScreen note in the README until code signing exists.
- [ ] `/ponytail-audit` on the whole repo; debt ledger reviewed; no `ponytail:` shortcut left in a safety-critical file.
- [ ] Disclaimer and Claude Code disclosure visible in the README.

---

## 8. Open decisions: resolve at these milestones

| Decision | Resolve at |
|---|---|
| Shell: Tauri, Electron or pywebview | 0a |
| Latency targets and draw rate | 0b |
| Safety defaults ($500, 2%, 10-minute cutoff); keep-Windows-awake setting | Paper-test gate |
| Key storage: keychain vs settings file | 1 |
| "each time" / "one position at a time" parsing | 3 |
| Provider presets beyond OpenRouter and Groq | 3 |
| History depth for 1 week / 1 month | 9 |
| News source availability on Basic | 10 |
| Ranking formula weights | 11 |
| Profile values, simulation defaults, range definitions | 12 to 13 |
| Analyst ratings | 15 |
| Drawing tools on Lightweight Charts | 16 |
| macOS / Linux timing, minimum Windows version | 16 |
| Review depth for generated non-safety code | After milestone 3 |
