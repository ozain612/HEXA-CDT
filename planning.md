# Project Plan: Natural-Language Trading Rules Bot

## 1. What this project is

A tool where the user types a trading instruction in plain English, and a bot carries it out automatically through the Alpaca API. The user never writes code or config. They write a sentence, click Update, and the system turns it into a rule the bot can run.

The project uses two APIs:
1. **Alpaca** (paper trading for now): market data and order placement.
2. **An AI model API** (provider chosen in section 10): used only to translate the user's English sentence into a structured rule. The AI never places trades itself.

The project will be open source on GitHub. It has **no paid version**: the user brings their own account and plan with each service they connect (section 9).

> This is one project: the rules bot, plus two research tabs in the same app, Recommendations (hot assets from the news) and Asset analysis (a manual, no-AI analysis of how three styles of trading, Safest, Medium and Risky, would have done over 1 day, 1 week or 1 month). The research tabs are described in section 16.

## 2. How it works (end to end)

1. The user types an instruction in the **command box** and clicks **Update**.
2. The AI model API converts the sentence into a structured rule.
3. The parsed rule is **shown back to the user for confirmation**, so a misread sentence is caught before anything is saved.
4. On confirmation, the rule is saved in two files (section 3).
5. The **bot** reads only the **Rules (Raw)** file. It watches market data and places paper orders on Alpaca when a rule's condition is met.
6. When an order executes, that rule is marked executed, stops, and its line turns red in the UI (section 7).

### Parser behavior

- If a command is missing a required field (for example the amount to invest), the parser **asks the user before saving**. It never guesses a missing amount.
- Opinion sentences ("looks like it will go up") are ignored. Only conditions and actions become rules.
- Ambiguous wording is shown back as an interpretation for the user to confirm.
- "Cash" and "equity" are defined terms that match the labels in the account bar (section 11.2). "Balance" inside a balance gate or a buy size (for example "10% of the balance" or "until the balance is under $35") means cash, and the confirmation shows "cash". "Account value", "total", or a plain "balance" elsewhere still asks which one is meant.

## 3. The two rule files

| File | Audience | Content |
|---|---|---|
| **Rules (Raw)** (JSON) | The bot | Structured rules: assets, schedule, condition, amount, status, order ID |
| **Rules** (text box) | The user | One instruction per line, plain text, **no tab spacing** |

- Each line in the Rules file has a **"-" button** to delete that instruction.
- Every instruction gets a unique **ID** stored in both files. Deleting removes the matching rule from both files by ID (never by line number, so nothing shifts).
- The text file contains only the plain sentences. Colors and statuses come from the JSON and are drawn by the UI.
- In the UI, each file has a tab with the same name: the **Rules** tab and the **Rules (Raw)** tab (section 11).

## 4. The asset box

The user selects which assets the bot is allowed to trade. This is called the **asset box**.

- It covers everything Alpaca can trade, not just stocks. As far as we know that is US stocks, ETFs, options and crypto (to be verified against Alpaca's docs).
- Each entry stores **symbol + asset class**, validated against Alpaca's list of tradable assets so users cannot add something that does not exist.
- **Rules can only target assets in the box.** If a command mentions an asset that is not in the box, the system says so instead of trading it.
- The bot applies different logic per asset class (for example, stocks trade only in market hours; crypto trades 24/7).
- **Phase 1:** stocks, ETFs, crypto. **Phase 2:** options (contracts have strikes and expiries, which makes rules much more complex).

## 5. Rule types

### 5.1 Single-asset trigger rule
Example: *"There is a high chance NVIDIA goes up today. Buy as soon as the price goes 1% above 200, or above the average of the last 5 minutes."*

The "or" in sentences like this is ambiguous (price >= 202? 5-minute average + 1%? whichever is lower or higher?). The parser must either ask the user or show its interpretation for confirmation before saving.

### 5.2 Scan rule
A rule that covers a group of assets, runs on a schedule, and acts on the ones that pass.

Example: *"Check these 10 stocks every 5 minutes. If the current price is at least 1% above the average from 10 minutes ago (the next 5-minute window), buy $100 of each stock that qualifies."*

How it is read:
- **Universe:** the 10 stocks selected from the asset box
- **Schedule:** every 5 minutes
- **Baseline:** average price over the 5-minute window from 10 to 5 minutes ago
- **Condition:** current price >= baseline + 1%
- **Action:** buy $100 of each qualifying asset, using Alpaca's dollar-amount (notional) orders

Rule fields: universe, interval, condition, amount, status.

### 5.3 Chained rule (rotation)

One command can create a chain of linked lines that run in order, each depending on the one before it.

Example: *"One asset at a time. Sell everything currently invested in NVDA if the price from 5 minutes ago is higher than the current price by 1.5%. Buy any asset with the sold value if its price has increased at least 0.5% from the 10-to-5-minute average. Sell that too if it drops 1% from the bought value."*

How it is read:
- **One asset at a time:** the chain holds at most one asset at any moment.
- **Step 1, SELL line (exit):** sell all NVDA if the price 5 minutes ago was 1.5% higher than the current price (the price dropped about 1.5% in 5 minutes).
- **Step 2, BUY line (rotation):** use the proceeds of the sale to buy an asset from the asset box whose current price is at least 0.5% above its 10-to-5-minutes-ago average. If several assets qualify, **the one with the biggest gain is chosen.**
- **Step 3, SELL line (stop loss):** sell that asset if it drops 1% below the price it was bought at.

Implementation notes:
- The BUY line does not know its asset until it fires, because the bot picks it at that moment.
- The stop-loss line is created only after the buy fills, because the entry price is not known earlier.
- The buy amount is the actual proceeds of the sale after it fills, not an estimate.
- Each line turns red when it executes (section 7).

Decided:
- The "1.5%" condition means a 1.5% drop from 5 minutes ago.
- If no asset qualifies for the buy, the bot stays in cash and keeps scanning on every interval. The chain shows **Waiting**. For stocks it scans only during market hours and resumes the next session. It never gives up on its own.
- After the stop loss sells, the chain ends and does **not** restart. The user can re-arm the whole chain with one button on its first line (re-arming follows the rules in section 7.2). An automatic restart could keep trading after a bad exit, which is the situation where the user most needs to be in control.

### 5.4 Trailing-stop rule

A BUY line followed by a linked SELL line that follows the price up.

Example: *"Looks like there is a high chance NVDA goes up. Invest as soon as you see an increase of 1% from the last 1-hour average, and sell as soon as it drops 1% from the highest point."*

How it is read:
- **BUY line:** buy NVDA when the current price is at least 1% above its average over the last hour.
- **SELL line (trailing stop):** created when the buy fills. It sells when the price drops 1% from its **highest price since the buy**. The sell level starts 1% below the buy price and only moves up as the price rises, never down.
- The sentence about "high chance of going up" is an opinion, not a condition, and is ignored by the parser.

Why "highest since the buy" and not "today's session high": if NVDA hit a high earlier in the day and has since fallen, a rule based on the session high could trigger a sell right after the buy. Measuring from the buy avoids that.

Implementation: use Alpaca's native trailing stop order where possible. It runs on Alpaca's side, so the stop keeps working even if the bot or computer is off.

### 5.5 Continuous rule with balance gates

Rules now have a **mode**: *once* (executes, then stops and turns red, see section 7) or *continuous* (keeps running until its own conditions or the user stop it). A continuous rule does not turn red. It shows a state instead: **Running**, **Waiting** (balance gate not met) or **Stopped**.

Example: *"Sell if any asset loses 1% from the last 10 to 5 minute average. Once the brokerage account has at least $100, buy assets that have increased 1% from the last 10 to 5 minute average, using 10% of the brokerage account balance, until the balance is under $35."*

How it is read:
- **Balance means cash** (confirmed), not total equity.
- **Sell:** any asset held by this rule that is at least 1% below its 10-to-5-minute average is sold.
- **Buy:** assets at least 1% above the 10-to-5-minute average are bought, using 10% of the cash balance for each buy.
- **Gates:** buying starts when cash is at least $100 and stops when cash is under $35. Between those two numbers the rule keeps its current state.
- Illustration: starting at $100, if each buy takes 10% of the remaining cash, cash falls to about $34.87 after 10 buys and buying stops. Sells return cash.

**Position limit (optional):** a continuous rule can say *"one position at a time"*. The parser stores it as `max_open_positions: 1`. While the rule holds a position it bought, it does not buy again, and it buys again only after that position is sold. A rule on one stock holds at most one position in that stock. A rule on a group holds at most one position in total, so it behaves like the "one asset at a time" chain in section 5.3. Without the limit, a continuous buy rule buys on every scan in which its condition is met and its balance gates allow, so a price that stays above the threshold can build several positions. The confirmation screen says this in plain words when a continuous buy rule has no position limit. Sells still cover only what the rule bought (section 5.7).

Decided:
- **"Any asset" means only assets this rule bought.** This matches the sell cap in section 5.7, so the rule can never sell something another rule or the user bought, and stocks the user already holds are not sold by it. Because "any asset" can be read literally, the confirmation screen says in plain words: "sells only what this rule bought".
- **Buying resumes only when cash is back to at least $100.** This matches "once the account has at least $100" and stops the rule flipping on and off around $35. While it waits, the rule shows **Waiting** with the reason, for example "cash below $100" (section 7.1).
- **Several stocks qualify in the same scan:** the one with the biggest gain (furthest above its average) goes first, and ties go to the lower symbol in alphabetical order, as in the rotation rule in section 5.3. Each buy takes 10% of the cash left at that moment, so later stocks get less. Each buy must still pass the minimum order size check (10% of $35 is only $3.50). A buy below the minimum is skipped and logged in the Activity tab (section 11.4).

New rule fields: mode (once or continuous), start balance, stop balance, buy amount as a percentage of cash, maximum open positions (optional).

### 5.6 Other sell triggers

Besides the exit, stop loss and trailing stop above, Phase 1 adds three more sell triggers:

- **Profit target:** *"Sell if it goes 3% above my buy price."* Like a stop loss, this is a linked SELL line created after the buy fills, because the entry price is not known earlier. If a rule has both a stop loss and a profit target, use Alpaca's native bracket/OCO order where possible, so one cancels the other on Alpaca's side.
- **Time-based exit:** *"Sell everything at 3:45 PM"* or *"sell 10 minutes before the close."* Times are stored in exchange time (America/New_York) and shown in the user's own time zone next to it. "Before the close" is rejected for crypto, which has no close; a fixed clock time is allowed.
- **Hold-time exit:** *"Sell 30 minutes after buying."* Like a stop loss, this is a linked SELL line created after the buy fills, and it fires a set number of minutes after the fill time. **Decided:** if the hold would pass the close, the line sells at a cutoff shortly before the close. The cutoff is a fixed number of minutes before the close, the same as in the "10 minutes before the close" exit above (a setting, 10 minutes by default). A BUY that carries a hold-time exit is not placed after that cutoff, because the position would have to be sold at once. The rule shows **Waiting** with the reason "too late in the session" and buys again next session. Crypto has no close, so its line waits the full hold time. The Asset analysis tab's suggestion sentences use this exit (section 16.2.5).

All of these follow the sell-rule safety in section 7.1: they only fire if the asset is actually held. Indicator-based exits (for example "sell when RSI is above 70") wait for Phase 2 with the indicators.

### 5.7 Two rules on the same asset

- **Ownership:** every buy is tagged with the ID of the rule that placed it, and the bot tracks how much each rule owns. A sell line sells **only what its own rule bought**. This is why a continuous rule and a rotation chain can both hold NVDA without selling each other's shares.
- **Whole-position sells:** a sentence like *"sell everything I have in NVDA"* is the one exception. The parser marks the rule as **whole position**, and the confirmation screen says so in plain words.
- **One order per asset per scan:** if several rules fire on the same asset in the same scan, a sell goes before a buy, and between equals the older rule (lower ID) goes first. The others are not marked executed, since they did not execute. They are evaluated again on the next scan.
- **Quantity cap:** a sell is limited to the quantity actually available (not already tied up in open orders), so the bot never oversells.
- **Overlap warning:** when a new rule targets an asset that another active rule already targets, the confirmation screen lists the overlap. It is a warning only, not a block.

### 5.8 Price definitions and not enough data

- **Current price:** the latest trade from the data stream. If there is none, the last 1-minute bar close.
- **Average over a window:** the simple mean of the 1-minute bar closes inside the window. The bot and the chart's shaded window (section 11.3) use the same function.
- **Stocks and ETFs:** a window must lie inside **one trading session**. Bars from the previous day never count.
- **Minimum data:** the window must contain at least **50% of the 1-minute bars it should have**. This counts bars, not clock time, because IEX-only data can have minutes with no trades. If there is not enough, the condition is **not evaluated**, the rule shows **Waiting** with that reason, and the Activity tab (section 11.4) logs "not enough data". The bot never trades on partial data.
- **Example:** a 1-hour average rule cannot fire at the 9:30 open. It needs 30 bars from the session, so the earliest is about 10:00, and later for thinly traded stocks.
- **Crypto:** trades 24/7, so there is no session gap. Only the 50% bar rule applies.

## 6. Example Rules (Raw) entry (illustrative)

```json
{
  "id": "r_0007",
  "text": "Check these 10 stocks every 5 min ... buy $100 of each that qualifies",
  "type": "scan",
  "mode": "once",
  "universe": ["NVDA", "AAPL", "TSLA"],
  "interval_minutes": 5,
  "condition": {
    "compare": "current_price",
    "against": "avg_price_window",
    "window_start_minutes_ago": 10,
    "window_end_minutes_ago": 5,
    "min_increase_pct": 1
  },
  "action": { "side": "buy", "notional_usd": 100 },
  "status": { "NVDA": "active", "AAPL": "executed", "TSLA": "active" }
}
```

The exact schema will be finalized during development. The example only shows the idea.

## 7. One-shot execution

This section covers rules in *once* mode. Continuous rules (section 5.5) keep running and show a state instead of turning red.

Once an order for an asset executes, that asset's rule **stops** until the user re-arms it (section 7.2).

- For a scan rule, this is **per stock**: the scan command is expanded into one line per stock. When NVDA is bought, only NVDA's buy line turns red and stops. The lines for the other stocks keep running.
- This also prevents repeated buying: a stock that stays above the threshold is not bought again on every scan.
- The JSON stores status, execution time and Alpaca order ID.
- Every order uses a **unique client order ID** and the status is saved immediately, so a crash or restart can never buy the same thing twice.
- **Red means executed.** Failed or rejected orders (no buying power, market closed) show in a different color so success and failure are easy to tell apart.

### 7.1 Buy rules and sell rules are separate

Buy rule lines and sell rule lines must look different in the Rules file, so the user can tell them apart at a glance. Red is still reserved for "executed".

Sell rules so far: an exit on a price drop, a stop loss relative to the buy price (section 5.3), and a trailing stop (section 5.4). A sell rule only fires if the asset is actually held, so the bot never sells (shorts) something it does not own.

**Display design (decided):**
- Every line starts with a small **BUY** or **SELL** label. It is text, so the difference never depends on color alone. BUY is blue, SELL is purple.
- Lines stay in one list, in the order they were created. The text file has no indentation, so chains are shown by the UI: a chain-link icon and a step number (for example 2/3) drawn from the JSON.
- State colors: **red** = executed, **orange** with a warning icon = failed (the reason shows on hover), **amber dot** = Waiting (the reason is shown next to it, for example "cash below $100", "not enough data", "market closed" or "too late in the session"), **green dot** = Running, **grey** = Stopped. A line with an unsaved edit gets a dashed outline.

### 7.2 Re-arming an executed line

An executed (red) line has a **button next to it** that turns it back to normal. The line becomes active again and the rule runs again.

Decided:
- Re-arming does not erase the execution record. The earlier order ID and time stay in the Activity log (section 11.4).
- A red line is read-only until it is re-armed. To edit it, re-arm it first.
- If a BUY line is re-armed while the asset is still held from the earlier buy, the bot asks the user to confirm first, because the rule would buy more.
- Re-arming a SELL line when the asset is not held shows a short message ("Nothing held, nothing to arm") and the line stays red, so the button never looks broken. The bot never sells what it does not own (section 7.1).

## 8. Safety

Because an AI turns sentences into orders and strangers will run this code, safety is part of the design from day one:

- **Strict validation:** the AI's output is never trusted. Every parsed rule is checked against a strict schema before it reaches the JSON file.
- **Confirmation step:** the user sees the interpreted rule before it is saved.
- **Asset box restriction:** the bot only trades assets the user explicitly added.
- **Safety limits in code:** maximum order size, maximum daily loss, and a kill switch. Their settings and behavior are in sections 8.1 and 8.2.
- **Paper trading by default.** Live trading needs a deliberate opt-in (a setting plus a typed confirmation, section 8.1), not just a different API key.

### 8.1 Safety settings and trading mode

The **Settings** tab has a **Safety and trading mode** card.

- **Maximum order size:** the largest buy order, in money. It applies to every buy the bot places. A buy above it is not placed: the line is marked **failed** with the reason "above the maximum order size", and the Activity tab logs it. The limit never blocks a sell. Sells are already capped by what the rule owns (section 5.7), and blocking one could trap a position. The confirmation screen warns when a rule's amount can exceed the limit (for example "10% of cash is $1,200 now, above your $500 limit"). The bot enforces the limit whether or not the warning was seen.
- **Maximum daily loss:** an amount in money or a percentage of equity. It is measured from the equity at the start of the trading day, with the day following exchange time (America/New_York), also for crypto. When equity falls below the start value minus the limit, the bot goes to **Halted** (section 8.2). Open positions are not sold.
- **Starting values:** both limits are pre-filled with placeholder values (section 17). In paper mode they apply as shown. In live mode the bot does not start until the user has saved the limits themselves.
- **Trading mode:** **Paper** (default) or **Live**. Switching to Live needs all of these:
  - a live Alpaca key saved in the Alpaca connection (section 10.4);
  - a confirmation dialog that shows the account ID and equity, where the user types the word LIVE;
  - the safety limits saved as above.
- **After the switch to Live:** the PAPER / LIVE badge (section 11.2) changes to LIVE in a warning color, and the bot starts **Paused** after the switch and after every restart in live mode. Switching back to Paper needs no confirmation. Pasting a live key alone never enables live trading.
- **Logged:** every change to these settings is written to the Activity log (section 11.4) with the old and new values.
- **Account-poll failure:** if account data (cash/equity) is unavailable or older than 90 seconds, the bot blocks BUYS and never blocks SELLS. The rule shows "waiting: account data unavailable" and resumes by itself when fresh data returns. It does not set Halted. Daily-loss halting is unchanged when the poll works.
- **Crypto:** removed from the asset box UI; the parser and the assets API reject crypto with "crypto is not supported yet". Crypto becomes a later milestone.

### 8.2 Bot controls and the kill switch

The bot has three states, always shown in the control bar next to the account bar (section 11.2) and in the tray menu (section 10.5):

- **Running:** the bot evaluates rules and places orders.
- **Paused:** the user paused it. No rules are evaluated and no new orders are placed. Orders already resting at Alpaca (trailing stops, brackets) keep working. Resuming looks only at current data and does not catch up on missed triggers (section 13). Alpaca keys can be changed only while Paused (section 10.4).
- **Halted:** the bot stopped itself because a safety limit was hit, or the user pressed the kill switch. It behaves like Paused, but it needs a manual resume and shows a banner with the reason.

**Controls:**
- **Pause / Resume:** a button in the control bar, also in the tray menu.
- **Kill switch:** a button that is always visible, in every window, and also in the tray menu. One click, no confirmation, because speed matters and it only halts the bot. It does this:
  1. stops evaluating rules at once;
  2. cancels the app's unfilled BUY orders (found by their client order IDs);
  3. leaves protective sell orders (stop loss, trailing stop, brackets) in place, so open positions stay protected;
  4. never sells a position, because selling in a hurry can make a bad situation worse;
  5. goes to **Halted** and shows a banner listing the open positions and the protective orders still resting, with a separate **Cancel protective orders** button that asks for confirmation.
- **Resume after Halted:** asks for confirmation and shows the reason. After a daily-loss halt on the same day it also shows the loss so far. The limit is measured from the start-of-day equity, so the bot halts again at once unless the limit was raised first.

**Persistence:** the state is saved. After a restart the bot comes back in the same state and reconciles with Alpaca before evaluating anything (section 13). Exceptions: the first run and live mode start **Paused**, and Halted stays Halted.

**Banner:** while the bot is Paused or Halted, a banner on every window says so and offers **Resume**, so a line that is not moving is never mistaken for a broken rule.

## 9. Open source (GitHub)

- **No paid version.** The project is free and open source. It has no paid tier, no hosted service and no accounts of its own. The user pays only the services they connect, with their own keys: an Alpaca market data plan (Basic is free), an AI provider (a free tier, a paid plan or a local model) and news sources. The app talks only to the services the user sets up in Settings.
- **All API keys are entered by the user in the Settings tab** (section 10.4): Alpaca, the AI provider and the news sources. None is shipped with the app. The backend stores them in a local settings file that is in `.gitignore`. A `.env` file, if present, overrides the settings file, which is useful for servers and tests, and a `.env.example` is committed. The git-ignore rule is set up before the first commit, because keys that reach git history must be treated as compromised.
- README includes a clear "not financial advice, use at your own risk" disclaimer.
- A license is added (MIT is the common choice).
- **Credits for third-party libraries:** every open-source library used (chart library, SDKs) is credited in the README and in a `THIRD_PARTY_NOTICES` file with its license. Some licenses also require credit inside the app itself. For example, TradingView's Lightweight Charts (Apache-2.0) requires its attribution notice and a link to tradingview.com to be visible to users; the chart's attribution logo option covers the link. Whatever library is chosen, its license terms are checked and followed.

### 9.1 Built mostly with Claude Code

Most of this project is written with the help of Claude Code, so the plan, the repository and the review process are set up to suit that way of working.

- **This plan is the spec.** `planning.md` is kept in the repository, and the work is given to Claude Code one build-order milestone at a time (section 15), not as one big request. The plan is updated when a decision changes, so it never contradicts the code.
- **A `CLAUDE.md` file in the repository root** holds the standing rules for every session: the architecture (the bot is a separate process and never imports research code, section 16.5), the commands to run the tests and the app, and the hard rules below. It is written in milestone 0.
- **Hard rules for generated code**, repeated in `CLAUDE.md`:
  - No AI in the trading loop (section 12) or in the Asset analysis tab (section 16.3), and all AI output is validated and never trusted (section 8).
  - Every order uses a unique client order ID, and a sell never exceeds what its rule owns (sections 5.7 and 7).
  - Keys are never written to files that are committed, logged, or sent back to the UI (section 10.4).
  - Paper trading is the default, and live trading needs the explicit opt-in (section 8).
- **Tests come first for the money-handling code.** The rule engine, order logic and safety limits get their tests (section 14) before or together with the code, so generated code is checked by tests that were not written to fit it. A milestone is done only when its tests pass.
- **A human reads the safety-critical code.** The order placement, the safety limits, the kill switch, key handling and the local API protection (section 10.5) are read and understood by the owner before they are trusted, even when the tests pass. Generated code is not assumed correct because it runs.
- **Small steps and version control.** Each milestone is a branch with small commits, so any change can be reviewed and undone.
- **Dependencies are checked.** Claude Code may suggest libraries, so every new dependency is checked for its license and for whether it really exists and is maintained, then added to `THIRD_PARTY_NOTICES` (section 9).
- **Disclosure.** The README says the project was built mostly with Claude Code, next to the "not financial advice" disclaimer. Contributors are told that AI-written pull requests are welcome but must pass the same tests and review.

## 10. Tech stack

- **Language:** Python for everything.
- **Alpaca:** `alpaca-py` (paper trading, market data, orders).
- **AI parsing (decided):** the user chooses the provider and model in the Settings tab (section 10.2). No provider is built in or required. OpenRouter and Groq are offered as presets, and any other service that speaks the OpenAI-style API can be added with its base URL. The parser sits behind a small interface (sentence in, validated rule out). Section 8 still applies: the output is validated and never trusted, whichever provider or model produced it. The AI provider is used only by the parser and by the optional summaries in the Recommendations tab. The Asset analysis tab never calls it (section 16.3).
- **AI key and privacy:** API keys are stored by the backend only (section 10.2), never in the rules files and never committed to git. The user's sentences are sent to whichever provider is chosen, so the Settings tab says where they go and the README says so too. Rules text should never contain account numbers or keys.
- **Price logic:** pandas (averages, windows, percentage changes).
- **Backend:** FastAPI, holding all state (rules, statuses, asset box) and serving the UI.
- **Frontend (decided):** a React + TypeScript UI that runs inside a native desktop window (section 10.5) and talks to the FastAPI backend. Tabs are dockable panels that can be dragged out into separate native windows (section 11). Streamlit is not suitable for that.
- **Structure:** one background process for the bot that reads the JSON file, and a small separate UI that writes to the files. The UI can be swapped later without touching the bot.

### 10.1 Market data

**Decision:** the app works with whichever Alpaca market data plan the user has. **Basic** (free) is the default and the plan the project is tested on first. **Algo Trader Plus** is selectable in Settings from the start, and the user pays Alpaca for it directly: the project sells nothing. The data layer reads its feed and limits from one **Plan** setting (section 10.3), so switching plans is a setting and not a code change.

- The Basic plan is free and is the default for both paper and live accounts. Real-time streaming data comes from the IEX exchange only (roughly 2 to 3% of market volume). Full-market data is available through the REST API but delayed by 15 minutes. The request limit on Basic is 200 per minute, which is where the cap setting in section 10.3 starts.
- **Algo Trader Plus (the user's own paid plan):** per Alpaca's docs, real-time data from all US exchanges, unlimited WebSocket symbols, no restriction on the latest 15 minutes of historical data, and 10,000 historical requests per minute.
- On Basic, IEX-only prices can differ from the full market, and Alpaca describes the free feed as meant for testing, so the app is intended mainly for paper trading on Basic. A user on a paid plan gets full-market data, which suits live trading better. Live mode stays behind the explicit opt-in in section 8 on any plan.
- The backend fetches market data once and shares it with every window, so extra windows and charts do not multiply requests against the limit.
- **Decided:** the README states that the default is the free Basic plan with IEX-only data, that prices on it may differ from the full market, and that users on a paid Alpaca plan set it in Settings.
- **Basic plan limits that shape the design:** the latest 15 minutes of historical (REST) data are not available on the full-market feed, and live streaming is limited to **30 symbols**. A scan rule over more than 30 stocks cannot stream them all, so the bot polls the rest over REST inside the call budget (section 10.3), or the asset box warns when the watched list exceeds the limit. On a paid plan these limits do not apply, because the Plan setting removes them.
- **Thin data:** IEX has minutes with no trades. This is why the 50%-of-bars rule exists (section 5.8).

### 10.2 AI provider settings

A **Settings** tab lets the user choose how sentences are parsed. Nothing is hard-wired to one provider, because the project is open source and people will have different keys, budgets and preferences.

- **Provider:** pick a preset (OpenRouter, Groq) or **Custom**: a name, a base URL and an API key. Phase 1 supports services that speak the OpenAI-style chat API. That covers many lesser-known providers and local servers (for example Ollama or LM Studio, which need no key). Providers with a different API format are added with the API editor (section 10.4) or, for power users, as adapters (see Developer mode below).
- **Model menu:** after the key is entered, a **Load models** button asks the provider for its model list (the standard `/models` endpoint) and shows it in a searchable dropdown. If the provider has no list or the call fails, the user types the model ID by hand. The list is not filtered by capability, because providers do not report it reliably.
- **Test button:** sends one small sample sentence, checks the answer against the rule schema, and reports how structured output worked: **strict schema**, **JSON mode** or **prompt only**. The parser tries them in that order and uses the best one the model accepts. Weaker modes still work because every output is validated, but they need more retries. An optional **Run parser tests** button runs a few sentences from the golden set (section 14) and shows the pass count. It warns that this uses the provider's request quota.
- **Key handling:** the UI sends the key to the backend once. The backend stores it in a local, git-ignored settings file (an environment variable can override it), shows it masked and never sends it back. All calls to the provider are made by the backend, never by the UI.
- **Privacy notice:** when a provider is added, the UI states that rule sentences are sent to it. A provider on `localhost` is labeled "stays on this machine".
- **Switching providers:** changing provider or model only affects future parses. Saved rules are plain JSON and the bot never calls the AI. Each rule stores which provider and model parsed it (`parsed_by`), so a misread rule can be traced.
- **No provider set:** the Command box says to set one up in Settings, and nothing is saved.
- **Hosting note:** the backend listens on localhost by default. If it is ever hosted for other people, calls to user-supplied URLs need restrictions, since the server would be making requests to addresses chosen by users.

**Developer mode** (a toggle in Settings, off by default) adds options for advanced users:
- type any model ID, even one that is not in the list;
- extra request parameters and headers as JSON (temperature, max tokens, provider-specific options);
- an override of the parser's system prompt, with a **Reset to default** button;
- **custom adapters:** for an API that is not OpenAI-style, the user drops a small Python adapter file into an `adapters/` folder, documented in the README, and it appears as a provider option after a restart.

Developer mode changes only what is sent to the model. It cannot bypass schema validation, the confirmation step or the safety limits in section 8. The UI never runs code typed into a text box: a box that executes code would let anyone who reaches the UI run anything on a machine that holds trading keys. For the same reason, the API editor in section 10.4 holds declarative definitions, not programs.

### 10.3 Plan and request limits

Each user brings their own Alpaca keys, so request limits are a setting and not a constant.

- **Plan setting (Settings tab):** **Basic** (default) or **Algo Trader Plus**, matching the user's own Alpaca subscription. It drives three values from one place: the request cap (200 or 10,000 per minute), the data feed (IEX or all exchanges) and the streaming symbol limit (30 or unlimited). A third choice, **Custom**, lets the user type the three values by hand, for example if Alpaca changes its plans. The app cannot see the user's subscription, so the setting is the user's statement of it. If it is set higher than the real plan, Alpaca answers with rate-limit or permission errors, and the **Test** button on the Alpaca connection (section 10.4) tries a small request on the chosen feed and reports a permission error if the plan does not allow it.
- **Requests-per-minute cap (Settings tab):** a number box, default **200** on Basic and **10,000** on Algo Trader Plus (it follows the Plan setting). It is a self-imposed ceiling, not a way to get more calls: setting it above what the user's plan allows only produces rate-limit errors (429).
- **One rate limiter in the backend:** every Alpaca data call goes through it: bot, charts, Recommendations, Asset analysis, news and analysis jobs. It uses about 90% of the cap as a safety margin, since other scripts on the same key also count.
- **Bot reserve:** the trading loop is guaranteed a share of the budget (default 50%). Research jobs use the rest and slow down instead of failing, so an analysis job or a recommendations refresh can never starve the bot.
- **On a 429:** back off and retry (section 13). Order retries reuse the same client order ID.
- **Usage meter:** a small "calls this minute / cap" indicator, in Settings and next to the account bar, so the user can see why an analysis is slow.
- **Limits that stay:** the bar cache, the stock-count limit and the one-analysis-at-a-time rule (section 16.5) stay in place however high the cap is set.

### 10.4 API connections and the API editor

Everything the app connects to is set up in the **Settings** tab, with no file editing needed. **The app ships with no keys and no preset accounts.** Every connection starts as **not set**, and the user adds each one by hand.

**Connections list.** One card per connection, each with a masked key field, a **Test** button and a status (connected, failed, not set):
- **Alpaca:** key ID, secret, the paper or live endpoint, and the market data plan (Basic or Algo Trader Plus, section 10.3). Paper is the default. Choosing live still needs the opt-in and confirmation from section 8, so pasting a live key alone does not enable live trading.
- **AI provider:** presets, plus **Add custom provider** (section 10.2).
- **News sources:** one or more, with an **Add custom source** option (see below).

**News sources.** The news module can use several sources at once, each set up in Settings:
- **Presets:** **Alpaca News** (the default; it uses the Alpaca keys, so no extra key), **Marketaux** (the user's own key; its free plan is listed as 100 requests per day with 3 articles per request, which suits single-stock lookups better than the Recommendations list) and **RSS feed** (a URL and no key; items carry no ticker tags, so symbols are matched by cashtag or company name).
- **Add custom source:** opens the API editor with a news template already filled in: the endpoint, the query placeholders, and the mapping for headline, summary, URL, time, source and symbols. The user edits it and presses Test. Any news API that returns JSON over HTTPS can be added this way, however unpopular.
- **Per source:** an on/off switch, a status, a Test button, and an optional **daily request cap**, so a source with a small quota (for example a free plan) is never run over. A user with a paid plan at that provider raises or removes the cap. Its calls go through the rate limiter (section 10.3).
- **Merging:** items from all enabled sources are turned into one format (headline, summary, link, time, symbols, source). Duplicates are removed by link, then by near-identical headline. Every row still shows which source it came from.
- **No source set:** the Recommendations tab says to add a news source in Settings, and the Asset analysis tab does not use news in its first version.
- Only Alpaca is offered for the broker and market data for now. Custom providers apply to the AI provider and the news source.

**Key handling (all connections).** The UI sends a key to the backend once. The backend stores it, shows it masked and never sends it back. All outgoing calls are made by the backend, never by the UI.

**Changing Alpaca keys.** The bot must be paused first (section 8.2), and the UI refuses the change while it runs. The state store records the account ID, and if the new keys belong to a different account, the UI warns that saved positions and orders belong to the old one and asks the user to confirm. The account bar reloads after the change.

**API editor.** A code-style editor in Settings, with syntax highlighting, validation and a **Test** button, for adding a connection the presets do not cover: a custom news source, or an AI provider that is not OpenAI-style. The user writes a **definition** in JSON, not a program:
- name, base URL and how the key is sent (header name, or query parameter), with the key stored apart from the definition as `{{api_key}}`, so definitions can be shared or exported without secrets;
- one or more **endpoints**: method, path, query and body templates, with a small fixed set of placeholders (`{{api_key}}`, `{{symbols}}`, `{{from}}`, `{{to}}`, `{{limit}}`);
- a **response mapping** that points to the fields the app needs. For a news source these are headline, summary, URL, time, source and symbols. For an AI provider it is the text of the reply, which then goes through the normal schema validation (section 8).

**Why a definition and not code.** Code typed into a box and run by the backend would let anyone who reaches the UI run anything on a machine that holds trading keys (section 10.2). A definition cannot do more than make the HTTP calls it describes. The backend adds the safety limits itself: HTTPS only (except `localhost`), timeouts, a response size cap, and every call goes through the rate limiter (section 10.3). The Test button shows the exact request that would be sent, with the key masked, and the mapped result.

**Power users.** A source that cannot be described as a definition still uses a Python adapter file in the `adapters/` folder (section 10.2). That stays a file on disk, edited outside the app.

### 10.5 Desktop app and platforms

**Decision:** the app is a **native desktop app with real windows**, not a browser page. **Windows comes first.** macOS and Linux come later.

**Frontend language (decided):** TypeScript with React, running inside the desktop shell. It is web code, so it needs no change when other systems are added.

**The shell:**
- **Tauri (first choice):** a small native shell that shows the UI in the system web view. On Windows that is WebView2, which is Chromium-based and updates itself. Tauri's docs say it comes with Windows 11 and that Tauri's installer adds it on older versions. Tauri can bundle a program built with PyInstaller as a "sidecar" and start it with the app. That is how the Python backend is shipped, so users do not need to install Python. The drawback for this project is that building Tauri needs the Rust toolchain, although the app code itself stays in TypeScript and Python.
- **Electron (fallback):** ships its own Chromium and bundles the backend the same way, with a bigger install. It is used if the spike shows a problem with Tauri.
- **Python-only option to try in the spike:** a window library such as pywebview, which opens a native window from Python. It was not checked yet. It would keep the project Python-only, with no Rust.

**Real windows for dragged-out tabs (the main requirement):**
- Dockview, the docking library, lists pop-out windows as a feature and is MIT licensed. The spike must prove that a tab dragged out becomes a real native window inside the shell, because how a page-level pop-up behaves inside Tauri was not verified.
- **Fallback the design already allows:** state lives in the backend, so a dragged-out tab can simply be a new native window, created with the shell's window API (Tauri has one, `WebviewWindow`), that opens the same UI showing that one tab. It is another view of the same state, so nothing needs syncing.

**How the app runs on Windows:**
- **One installer** installs the shell and the bundled backend. Windows SmartScreen warns about unsigned installers, so code signing is needed for a smooth install. Until then the README explains the warning.
- **Backend and bot:** the shell starts the backend, and the backend starts the bot as a child process.
- **Window closed:** closing the main window hides it in the **system tray**, and the bot keeps running. The tray menu shows the bot status (Running, Paused, Halted) and has **Pause** or **Resume**, the **Kill switch**, **Open** and **Quit**. Quit asks for confirmation if rules are active, then stops the bot.
- **Sleep:** a sleeping computer pauses the bot (section 13). An optional setting could keep Windows awake while rules are active. Whether to include it is open (section 17).
- **Local API protection:** the backend holds trading keys, so other programs and web pages on the machine must not be able to call it. It listens only on `127.0.0.1`, on a random port chosen at each start, and every request must carry a secret token generated at start and known only to the shell. Requests with a wrong Origin or Host are rejected.
- **Data location:** settings and data live in the user's AppData folder (for example through the `platformdirs` library).

**Rules for cross-platform code** (so macOS and Linux stay easy to add):
- `pathlib` everywhere, UTF-8 files with `\n` line endings, and lowercase file names.
- **Time zones:** exchange times use America/New_York (section 5.6) through Python's `zoneinfo`, which needs the `tzdata` package on Windows. It is a listed dependency.
- **File swaps:** Windows can refuse to replace a file that another process has open. The bot reads Rules (Raw) in one go and closes it, and the writer retries briefly (section 11.1).
- **Windows-only code** (tray, keep-awake, key storage) sits behind small interfaces, so other systems can add their own.

**Later: macOS and Linux.** The same UI and backend, with a different web view in the shell: WKWebView on macOS, and WebKitGTK on Linux, whose version depends on the distro and varies the most (Tauri's docs). Each system is added once the Windows version is stable, with its own CI job, its own bundled backend, and code signing where the system needs it.

### 10.6 Live data and chart latency

**Goal:** the chart and the bot see a trade as soon as the data provider delivers it, and the user can always tell how fresh the data is. The app cannot be faster than the user's plan allows: on Basic the stream carries IEX trades only, for up to 30 symbols (section 10.1).

- **One stream, shared:** the backend opens a single WebSocket connection to Alpaca's stock stream, on the feed set by the Plan setting (IEX on Basic, all exchanges on Algo Trader Plus). The bot, every chart in every window, the Assets rows and the research tabs all read from it through the backend, and windows never talk to Alpaca. Alpaca refuses a feed that is not in the user's subscription during authentication, and Settings shows that as a plain error.
- **Channels used:** **trades** (the current price and the forming candle), **minute bars** (the official closed candle) and **updated bars** (corrections when a late trade changes a closed bar). Quotes and daily bars are not used at first.
- **Candle in progress:** Alpaca emits minute bars only right after each minute mark, so a chart that waited for them would lag by up to a minute. The forming candle is built from trades instead: its open is the first trade of the minute, and its high, low, close and volume change with every trade. When the official minute bar arrives it replaces the built one, and an updated bar replaces it again if a late trade corrected it. The official data always wins. Candles longer than 1 minute are built from 1-minute bars plus the forming one. The bot's current price is the latest trade (section 5.8), the same source the chart draws.
- **Push to the windows:** the backend pushes every change over a local WebSocket to each open window, using the same secret token as the rest of the local API (section 10.5). The UI updates the last candle in place and adds a new one at each minute mark. It limits drawing to a fixed rate (a few times a second) so a busy stock does not burn CPU. The data itself is not limited, so candles stay exact.
- **Which symbols are streamed:** only the ones needed, in this priority: symbols in active rules, then open positions, then symbols with a chart open, then Assets rows. Subscriptions are added when a chart opens and removed shortly after it closes. Beyond the plan's symbol limit, lower-priority symbols fall back to REST polling at a slower rate inside the request cap (section 10.3) and are labeled "delayed". Rule symbols never lose their place.
- **Data age:** every chart and Assets row shows the time since the last trade. A thin stock that has been quiet shows "no recent trades" and is not drawn as a flat live line. If the stream is down, a banner says so and the charts show a stale badge. The bot's 90-second stale-data rule (section 13) uses the same age.
- **Reconnects and gaps:** if the stream drops, the backend reconnects with backoff and fills the gap with REST 1-minute bars, inside the request cap, so charts and the bot's averages have no holes. While it is disconnected the bot evaluates nothing (section 13).
- **Opening a chart:** it loads history by REST (cached), then attaches to the live stream and joins the two by timestamp, so there is no gap between them.
- **Hidden windows:** a hidden or minimized window stops drawing. When it comes back it gets the current state, including the forming candle, from the backend.
- **Measuring latency:** the backend timestamps each trade when it arrives. A panel in Developer mode shows the delay from trade time to receipt (provider and plan) and from receipt to drawn on screen (the app), so a slow chart can be traced to its cause. The milestone 0 spike records both, and targets are set after measuring (section 17).
- **Stream behavior measured 2026-12-05 (paper account, US market closed):** requesting SIP returned `{"T":"error","code":409,"msg":"insufficient subscription"}`. A second simultaneous stock stream on the same keys was refused: the first authenticated, the second returned `{"T":"error","code":406,"msg":"connection limit exceeded"}`. Subscribing to 30 symbols succeeded; 31 returned `{"T":"error","code":405,"msg":"symbol limit exceeded"}`. Two app instances both ran, but the shell uses one fixed app data folder, so an attempted `APPDATA` override did not create two data folders; one instance received test-feed trades and the other stayed at 0 trades with the connection limit. Separate-data-folder behavior is not verified.
- **Stream behavior measured 2026-12-07 (paper account, US market open):** the real Tauri Assets chart recorded 251 SPY trades over 391 s. A stale `.env` that overrode the saved Settings key caused `auth failed` on the websocket while the status still read `subscribed`; removing the stale file fixed it. The feed now checks the key against Alpaca before streaming and reports `auth failed` instead of claiming `subscribed`. This was not a second-connection or 406 case.
- **Not included:** an order book or quote ladder, and any speed beyond what the plan delivers.

## 11. User interface

**Layout:** a left side menu that is always visible in the main window. Each menu entry opens a sub window as a tab inside the main window. Any sub window can be ejected by button or drag into its own separate window (for example Rules on one monitor and Activity on another); it leaves the main window and returns when that window closes.

**Command box:** pinned at the top right of the main window, under the account bar. It is not a menu entry or a tab, so it is never closed, hidden or scrolled away. It has Eject only, which gives it its own window; while it is out, the pinned slot shows a Bring back button. Its fixed-width column can be resized and the width is remembered. The parsed rule and confirmation step appear in that column.

**Sub windows:**
- **Assets:** the asset box. Select which assets the bot may trade (section 4). Each asset row has a chart preview (section 11.3).
- **Rules:** the human-readable file. One plain line per instruction, no tab spacing, a "-" button on each line to delete it, red for executed lines with a button next to them to re-arm (section 7.2), a state (Running, Waiting, Stopped) for continuous rules (section 5.5), and buy and sell lines looking different (section 7.1). Lines are editable, with their own Update button (section 11.1).
- **Rules (Raw):** the machine-readable (JSON) file the bot actually reads, shown read-only so the user can see what the bot sees.
- **Activity:** a time-ordered log of what the bot did and why (section 11.4).
- **Settings:** all API connections (Alpaca, AI provider, news sources, each with an Add custom option) with a test button each, the model menu, Plan and request cap, the Safety and trading mode card (section 8.1), the API editor and Developer mode (sections 10.2 to 10.4).
- **Recommendations:** the hot assets for today, found from the news (section 16.1).
- **Asset analysis:** manual, with no AI. Type a stock or a list, choose 1 day, 1 week or 1 month, and see how the Safest, Medium and Risky profiles would have done, with a suggestion sentence for each (section 16.2).

**Design principle:** state lives in the backend, not in the windows. Every sub window, including one ejected into its own window, is only a view of that shared state. A sub window exists in one window only, so a line turning red shows there with no syncing between copies.

**Frontend choice (decided):** React + TypeScript inside a native desktop window, Windows first (section 10.5). A docking library (dockview is the candidate) lets tabs be dragged out into their own real windows. Because state lives in the backend, a popped-out window is just another view that talks to the same API, so no window-to-window syncing is needed. Docking and real pop-out windows are the first thing to prove (section 15, milestone 0), before anything is built on top.

### 11.1 Editing in the Rules tab

Users can edit lines directly in the Rules tab and click an **Update** button there, which updates Rules (Raw) using the AI.

- Only lines that were **changed** are sent to the AI. Unchanged lines keep their existing rule, so a line the user never touched cannot be silently re-interpreted.
- An edited line goes through the **same confirmation step** as the Command box: the parsed rule is shown back and the user approves it before it is saved. Both Update buttons (Rules and Command) share one parse, confirm and save pipeline.
- Until the edit is confirmed, the **old rule keeps running**. If parsing fails or the user cancels, nothing changes. An edited line that is not yet saved is marked as unsaved.
- Rules (Raw) is written all-or-nothing (write a temporary file, then swap it in), so the bot never reads a half-written file. On Windows a swap can fail while the bot has the file open, so the bot reads the whole file and closes it at once, and the writer retries briefly (section 10.5). The bot picks up changes on its next scan.
- New lines typed in the Rules tab are treated like a command typed in the Command box.

### 11.2 Account bar

An always-visible bar at the top of the screen shows **Cash** and **Total equity** from the connected Alpaca account, refreshed regularly. The user can glance at it while writing a command and use the correct words.

- **Defined terms:** the two labels are the official words for commands. The parser treats "cash" and "equity" exactly as shown. "Balance" inside a balance gate or a buy size means cash and is shown as "cash" on confirmation. "Account value", "total", or a plain "balance" elsewhere asks the user to choose.
- **Detached windows:** a window dragged out of the main window shows a compact version of the bar, so the Command window keeps its reference numbers.
- **PAPER / LIVE badge:** shown next to the numbers so it is always clear which account is connected.
- **Bot status and controls:** the bar also shows the bot status (Running, Paused, Halted) with **Pause / Resume** and the **Kill switch** (section 8.2). The compact bar in a detached window has the same controls, so the kill switch is one click away from every window.
- The numbers come from the backend like all other state, so every bar stays in sync.

### 11.3 Assets tab details

**Asset rows:** each row shows the symbol, asset class, current price, quantity held, average buy price, position value, unrealized profit/loss and today's change.

**Preview chart:** a dropdown button on each row opens a small chart inside the row. It loads only when opened, so many assets do not load many charts at once.

**Full chart:** an eye icon on the preview opens a large overlay window with the full chart, where the user can change the range and everything else.

**Range and interval:** two separate controls. *Range* is how much time is visible (for example 1 hour or 5 days). *Interval* is the size of each candle. The smallest interval is **1 minute** (decided; 30-second candles were dropped, since Alpaca's bars start at 1 minute). Values are entered as a number plus a unit.

**Chart features, in phases:**
- Phase 1, core: candlestick, line and area views, zoom and pan, crosshair with price and volume details, volume bars, range presets plus a custom range, log and percent scale, live updates built from the trade stream with a data-age indicator (section 10.6).
- Phase 1, specific to this project: markers for every buy and sell the bot made, lines for each rule's levels (buy trigger, stop, trailing stop), and shading for the 10-to-5-minute window that rules use.
- Phase 2: indicators (moving averages, VWAP, Bollinger bands, RSI, MACD).
- Phase 3: drawing tools (trendlines, horizontal lines, measure tool), comparing with another asset, screenshot export.

**Chart library (decided):** TradingView's Lightweight Charts (Apache-2.0), used as the base instead of building from scratch. It works in a React app and covers candlestick, line, area, volume, markers and price lines. Its attribution requirements are followed (section 9) and its license is re-checked in milestone 0 before building on it. Phase 2 and 3 features that it lacks (such as drawing tools) are added on top or by adding a plugin, which is a later decision.

**Same data for chart and bot:** the chart uses the same data feed as the bot, so what the user sees is what the bot sees (see section 10.1).

### 11.4 Activity tab

A time-ordered log of what the bot did and why. It answers "why did this rule buy, wait or fail?" without reading any file. It is the log mentioned in sections 5.8 and 7.2.

- **Orders:** placed, filled (partly or fully), rejected and cancelled, with the rule ID, symbol, side, amount, price, and the Alpaca and client order IDs.
- **Rule events:** executed, failed with the reason, re-armed, and the user's own saves, edits and deletes (with the sentence as written).
- **Waiting and skips:** why a rule did not act, for example "not enough data", "market closed", "cash below $100", "too late in the session", "below the minimum order size" or "above the maximum order size". One entry is written when a reason starts and one when it ends, not one per scan, so the log stays readable.
- **Safety and controls:** pause, resume, kill switch, halts with the reason, trading mode and limit changes (old and new values), and Alpaca key changes (only that the keys changed and the account ID, never the key).
- **Errors:** data unavailable, rate limited, AI or news source failures, and the result of the reconciliation after a restart (section 13).
- **Display:** newest first, in the user's time zone with the exchange time on hover. Filters for rule, symbol and type (orders, rule events, waiting, safety, errors), plus a text search. Each Rules line has a **History** link that opens this tab filtered to that rule, and the reason shown next to a Waiting line is the latest waiting entry for it.
- **Same everywhere:** like all state it lives in the backend, so every open window shows the same entries as they happen.
- **Storage:** an append-only file or table in the app data folder (section 10.5). Order, rule-event and safety entries are never dropped automatically. The other entries rotate by a size setting, oldest first. Keys, secrets and the local API token never appear in any entry.
- **Export:** an **Export** button saves the filtered entries as CSV or JSON, for example to attach to a bug report.
- **Read-only:** the tab cannot change rules or orders.

## 12. How this differs from existing tools

Tools like the Alpaca MCP server, Alpaca's ChatGPT app and various LLM trading agents already let users talk to an AI and have it trade. They are **chat-to-immediate-action**.

This project builds **persistent, human-readable, user-editable rules** parsed from English and executed by a **deterministic bot**:
- Rules survive restarts and run without anyone being in a chat.
- Every rule is visible in a plain list and can be deleted with one click.
- The user confirms each parsed rule before it is saved.
- The same rule always behaves the same way, with no AI in the trading loop.

(Based on a quick search. Before naming the repo, do a GitHub search for similar projects.)

## 13. Error handling

The bot must fail safe: when something is wrong, it does less, never more.

- **Stale or missing data:** if Alpaca data is unavailable, rate limited (the request cap, section 10.3) or older than 90 seconds, the bot retries with backoff and evaluates nothing. Rules show **Waiting** and the UI shows a "data unavailable" banner. It never trades on stale prices. If the live stream drops, the backend reconnects with backoff and fills the gap from REST bars (section 10.6).
- **Transient order errors** (network, 5xx): retry with the **same client order ID**, so a retry can never create a second order.
- **Rejected orders** (no buying power, asset halted, market closed, or above the maximum order size, section 8.1): the line is marked **failed** (orange, with Alpaca's reason) and paused until the user re-arms it. A failed order never counts as executed.
- **Partial fills:** a buy line is not executed until filled. If it is partly filled, the linked sell lines (stop loss, profit target, trailing stop) are created for the filled quantity only, and the rest is cancelled.
- **Crash or restart:** before evaluating anything, the bot reconciles with Alpaca. It lists open and recent orders by client order ID and updates the JSON, so state is correct even if the crash came between "order sent" and "status saved".
- **Window closed:** the app keeps running in the system tray, so the bot keeps running. Only **Quit** stops it, with a confirmation if rules are active (section 10.5).
- **Bot or computer off:** Alpaca-side orders (trailing stops, brackets) keep working. Everything else pauses. On restart the bot looks only at current data and does **not** catch up on missed triggers.
- **AI API down or invalid output:** Update shows an error and saves nothing. The old rules keep running. One automatic retry is made if the output fails schema validation.
- **Market closed:** stock and ETF rules are not evaluated outside market hours and show Waiting. Crypto rules are unaffected.
- **Safety limit hit** (daily loss or the kill switch, section 8.2): the bot goes to Halted, shows a banner with the reason, and needs a manual resume. Open positions are not sold.

## 14. Testing

Because the bot is deterministic, it can be tested properly before any real order:

- **Rule engine unit tests:** the engine is pure functions (window averages, conditions, state changes) tested against fixed bar data, including the cases in section 5.8 (not enough data, windows crossing a session boundary).
- **Parser test set:** a golden file of English sentences and the expected rule JSON. It holds every example in this document plus the bad cases: missing amount, opinion sentences, ambiguous "balance", assets not in the box. In CI the AI call is mocked. The real API is run against the set on demand to catch drift, and the same set is used to compare models (the **Run parser tests** button in section 10.2). A mock server that speaks the OpenAI-style API tests model listing, the fallback from strict schema to JSON mode to prompt only, and failures such as a bad key, an empty model list or malformed output.
- **Replay mode:** the same engine runs on historical Alpaca bars with a simulated clock and a fake broker. It lets the user try a rule on past days before arming it.
- **Dry-run mode:** live data, but orders are only logged, not sent.
- **Crash tests:** kill the bot between "order sent" and "status saved" and check that nothing is bought twice (section 7).
- **Safety tests:** the maximum order size blocks a buy and never a sell. The daily loss limit halts the bot. The kill switch cancels unfilled buys, keeps protective sells and sells nothing. Halted survives a restart, and live mode and the first run start Paused (section 8). Live mode cannot be switched on without the saved key, the typed word and the saved limits.
- **Live candle tests:** recorded trades are replayed through the candle builder. The forming candle follows each trade, the official minute bar replaces it, an updated bar corrects it, and a dropped connection is filled from REST bars without a hole (section 10.6).
- **Plan settings:** the rate limiter, the data feed and the streaming symbol limit follow the Plan setting. The paid-plan path is tested against a mock server, because the project has no paid account. The README marks it "not tested on a real paid account" until a contributor with that plan confirms it.
- **Paper soak test:** run on paper trading for a while before the live opt-in is even offered.
- **Windows first:** the unit tests and the replay tests run on Windows in CI, so a path, time zone or file-locking problem shows up before release. macOS and Linux are added to the CI matrix when those systems are added (section 10.5).

## 15. Build order

Each milestone is one branch, built with Claude Code (section 9.1). A milestone is done only when its **Done when** line is true and its tests pass (section 14). Milestone numbers are used elsewhere in this plan, so they are never renumbered.

### Stage A: prove the base

**0a. Shell spike (Windows).** Prove the desktop shell before anything is built on it.
- Builds: a native window with docking, and a tab dragged out into a real second window (Tauri first, Electron as the fallback, section 10.5); the Python backend started as a bundled program with the local token protection.
- Done when: a tab can be dragged out into a real window, the bundled backend starts and stops with the app, and the shell choice (Tauri or Electron) is written down in section 17.

**0b. Data spike.** Prove the data side.
- Builds: Lightweight Charts with live updates, the delay from trade time to screen measured and recorded (section 10.6), the Alpaca paper connection, and a check of the license terms.
- Done when: a live chart updates from the paper stream, the two latency numbers are recorded, and the latency targets in section 17 are set from them. **Done 2026-12-07:** harness and in-app runs during US market hours; in-app receipt-to-drawn p95 12.9 ms meets the 16 ms target (a single 18.3 ms max is accepted).

**1. Backend skeleton.**
- Builds: FastAPI, state store, settings file and optional `.env` override, safety limits (section 8.1), bot state with Pause and kill switch (section 8.2), the Activity log store (section 11.4), account bar, the rate limiter and the Plan and request-cap settings (section 10.3).
- Done when: the bot can be paused, resumed and halted, the state survives a restart, and the limiter holds calls under the cap in a test.

### Stage B: a working bot on paper

**2. Rule engine, fake broker and replay mode.**
- Builds: the engine, a fake broker, and replay on recorded bars, with one single-asset trigger rule written by hand as JSON (no AI yet).
- Done when: a replay gives the expected trades on a fixed example, and no rule ever uses a bar from its own future.

**3. Parser and confirmation pipeline.**
- Builds: the Command, Rules and Rules (Raw) tabs for single-asset rules; the Settings tab with the connections list (Alpaca, AI provider), model menu and test buttons (sections 10.2 and 10.4); the Safety and trading mode card with the live opt-in (section 8.1).
- Done when: a sentence becomes a confirmed, saved rule; the golden test set parses as expected; "each time" and "one position at a time" parse as decided in section 5.5; live mode cannot be switched on without the saved key, the typed word and the saved limits.

**4. One-shot execution.**
- Builds: the red state, re-arm, delete and edit, and the Activity tab (section 11.4). The bot reads its current price (the latest trade, section 5.8) from the shared live stream (delivered early in milestone 4).
- Done when: a rule places a paper order once, shows red, and its history is visible in Activity.

**5. Asset box and live data.**
- Builds: the asset box, the Assets tab with rows and preview charts, and the live data stream with the data-age indicator (section 10.6). The bot's current price switches from REST polling to the shared stream.
- Done when: rows update live, a stale or dropped stream shows its banner, and the stream falls back to REST bars without a gap.

**Paper-test gate.** Before milestone 6, run milestones 0 to 5 on paper for about a week. Fix what the Activity log shows. Do not start the larger rule types on top of an unproven base.

### Stage C: the full rule set

**6. More rule types.** Scan rules, trailing stop, stop loss, profit target, time exit and hold-time exit.
- Done when: each type has a fixed-data replay example with its expected trades.

**7. Chained rotation and continuous rules.** Rotation chains, continuous rules with balance gates, and the position limit.
- Done when: a continuous rule with the limit never holds two positions, and the bot's trades match the analysis trades on the same bars (section 16.7 tests).

**8. Full chart and release basics.** Live candle building, markers and rule lines, the request usage meter, error-handling hardening, README, licenses and third-party notices.
- Done when: the candle tests in section 14 pass and the README is complete, including the "not financial advice" notice and the paid-plan caveat.

### Stage D: research tabs

Milestones 9 to 15 need replay mode and the parser (milestones 2 and 3). The suggestion sentences (milestone 12) also need the hold-time exit and continuous rules (milestones 6 and 7).

**9. Research data layer.** The bar cache, a real-call check of how many earlier days of 1-minute bars the plan returns, computed facts, and the Asset analysis top strip (overview and data quality badge). No AI (section 16).
- Done when: the available history is recorded in section 17 and unavailable ranges are greyed out with the reason.

**10. News module.** A small `NewsSource` interface with Alpaca News (Benzinga) as the first adapter, the News sources list in Settings with the Alpaca News, Marketaux and RSS presets and **Add custom source** (section 10.4).
- Done when: one real call confirms whether Alpaca News is included on the user's plan, items from several sources are merged without duplicates, and every item shows its source. The News timeline on the analysis chart is a later addition (section 16.2.7).

**11. Recommendations tab.**
- Done when: it ranks assets from the news, shows sources on every row, works with no AI provider set (headlines only), and its only action is **Add to asset box**.

**12. Asset analysis engine for one stock, range 1 week.** The three profiles (Safest, Medium, Risky), the scoring in section 16.2.3, the profile table, chart markers, trade list and suggestion sentences with a Copy button. It runs as a background job with progress, cancel and caching, because even 1 week takes time. No AI. The first range is **1 week**, because 1 day usually has too few trades to trust.
- Done when: the scoring tests in section 16.7 pass, the net result is shown as prominently as the profit count, a running analysis can be cancelled, and a repeat run uses the cache.

**13. Other ranges.** 1 day and 1 month, using the same job machinery as milestone 12, plus the consistency check.
- Done when: both ranges run through the same job path, the consistency check flags a profile whose two halves disagree, and results below the minimum trade count are labeled.

**14. Several stocks and the review panel.** A list or the whole asset box in one run, and the rule review panel on the Command box.
- Done when: the stock-count limit and the one-job-at-a-time rule hold, and the panel never blocks saving.

**15. Later additions** (section 16.2.7): behavior profile, news timeline on the chart, own settings, exit calibrator, journal, analyst ratings. Each is its own small milestone, chosen after using the tab.

### Stage E: later

**16. Phase 2** (options, indicators) and **Phase 3** (drawing tools, comparison, export).

## 16. Research tabs: Recommendations and Asset analysis

Two tabs in the left menu of the same app (section 11) that help the user decide what to trade and what rule to write. They are not a separate project. They share the market data feed (and Recommendations uses the news source), but each works on its own.

### 16.1 Recommendations tab (hot assets today)

Automatic. It shows which assets are **hot today** according to the news.

- **What it lists:** assets that are in today's news, ranked. Each row shows the symbol, asset class, why it is in the news (one or two sentences), the news items behind it (source, time, link), and today's move so far (price change and volume).
- **How "hot" is decided (in code, not by the AI):** how many separate news items mention the asset today, how recent they are, and how much the price and volume have moved so far today. The ranking formula is simple and written in the README, so it can be tuned.
- **Where symbols come from:** ticker tags or cashtags in the news items, if the news source provides them (section 17). Every symbol is validated against Alpaca's list of tradable assets (section 4). The AI is not allowed to add a symbol that is not in the fetched news.
- **What the AI does:** it only writes the short "why it is in the news" summary from the fetched headlines. It does not rank and it does not predict. If no AI provider is set, each row shows the headlines only.
- **What it is not:** the tab says an asset is *in the news*, not "buy this". It is a list of candidates, with the notice in 16.6.
- **Scope:** every tradable asset, not only the asset box, since its purpose is to find new ones.
- **Actions per row:** **Analyze** (opens the Asset analysis tab with that symbol) and **Add to asset box** (section 4). It cannot create rules or orders.
- **Data cost:** it loads on click and is cached for a few minutes. Prices are fetched in one multi-symbol request for the top candidates only (for example 20), so it stays well inside the request cap (section 10.3).

### 16.2 Asset analysis tab (manual)

Manual, and it **uses no AI at all**. Every number, label and sentence is computed in code or built from a fixed template. The user picks a stock (or a list), picks a range and clicks Analyze. Nothing runs until they do. The tab answers one question: **over the chosen period, how would a safe, a medium and a risky way of trading this stock have done?** **The tab only suggests.** It never sends anything to the Command box and never creates, edits or deletes a rule.

**Layout:** the chart in the middle (the same chart as section 11.3, with its range and interval controls), showing the buy and sell markers of the selected profile, and a side panel with the sections below. The tab can be popped out like any other (section 11). Long jobs show progress and have a cancel button.

#### 16.2.1 Range options

The user chooses how far back the analysis looks:

| Range | Stocks and ETFs | Crypto |
|---|---|---|
| **1 day** | the latest session (today so far, or the last full session if the market is closed) | the last 24 hours |
| **1 week** | the last 5 sessions | the last 7 days |
| **1 month** | the last 21 sessions or so | the last 30 days |

- **A longer range takes longer.** It has more bars to fetch and more signals to test. The analysis runs as a background job with a progress bar and a cancel button, and the tab shows a rough time estimate before it starts. Bars are cached, so a repeat run on the same stock is fast.
- **History limit:** how many earlier days the user's plan returns is checked in milestone 9 (section 17). A range the data cannot cover is greyed out, with the reason shown.
- A session that is still running is labeled "so far".

#### 16.2.2 The three profiles

Every profile is the same rule shape with different settings: **buy when the price is at least T% above its N-minute average, hold for N minutes, then sell.** The profiles differ in how long the average is.

| | Safest | Medium | Risky |
|---|---|---|---|
| **Average window (N)** | long (starting value 60 min) | middle (30 min) | short (5 min) |
| **Hold time** | same as N | same as N | same as N |
| **Entry threshold (T)** | larger (1%) | middle (0.5%) | smaller (0.3%) |
| **Style** | few trades, slow moves | in between | many trades, fast moves |

- The values above are **starting values**. They live in one settings file so they can be tuned on real data (section 17).
- All three use the same trade size, the same slippage and the same data.
- The names describe the intended style, **not a result**. A short window does not automatically earn more, because it also reacts to noise and pays slippage more often. The tab therefore shows what each profile actually did (16.2.4) and says so when the data contradicts the expectation.

#### 16.2.3 How a profile is scored

**Decided:** profit is counted per trade, and the result of a trade is measured by holding it for the same length as the window.

1. The engine walks through the 1-minute bars of the range, one session at a time.
2. A **signal** happens when the price is at least T% above the N-minute average. The average follows the price definitions in section 5.8: the window must lie inside one session and hold at least 50% of its bars.
3. The **entry** is filled at the next bar's open plus slippage. The **exit** is N minutes later, at that bar's open minus slippage. No bar from the future is ever used.
4. **One trade at a time.** Signals that appear while a trade is open are ignored. Scanning resumes after the exit.
5. **Entries that cannot finish their hold before the close** are skipped and counted separately. A live rule buys only before the close cutoff and then sells at the cutoff (section 5.6), so these are not full-length trades. Crypto has no close.
6. A trade is a **profit** if its result after slippage and fees is above zero.
7. The tab counts **how many trades made a profit out of all trades**. The tab shows that count together with the net result, side by side, because a high profit count with a negative net result is a bad rule.

#### 16.2.4 What the tab shows

**Top strip (overview):** open, high, low, current price, change and volume for the chosen range, the same numbers for a benchmark (SPY by default, changeable) so the user can see whether the move belongs to the stock or to the whole market, and a **data quality badge** showing how many of the expected 1-minute bars exist (section 5.8).

**Profile table**, one column per profile (Safest, Medium, Risky):
- **Profit count and net result**, shown first and large, side by side with equal prominence: for example "Profit in 14 of 22 trades (64%)" next to "Net −$3.20 (−0.9%)". Neither is shown without the other.
- Number of trades and the days covered.
- Average win and average loss.
- Net result after slippage and fees, in money (at the trade size) and in percent. It is the number shown beside the profit count above.
- **Worst drop:** the largest fall of the running total.
- Skipped entries (16.2.3, point 5).
- **Consistency** (1 week and 1 month only): the profit count and net result for the first half of the range next to the second half. If they disagree strongly, the tab flags it, because the profile may only have worked in part of the period.
- **"Too few trades to trust"** when the number of trades is below the minimum (default 10).
- A one-line **measured note**, built from a template, when the result contradicts the expectation, for example "In this period Risky earned less than Safest."

**Chart and trades:** the user selects a profile and sees its buys and sells on the chart, with the shaded average window. A list under the table shows every trade: entry time, entry price, exit time, exit price and result.

The tab states that past behavior does not guarantee future behavior, and that one day is a small sample.

#### 16.2.5 Suggestion sentences

Under each profile there is a ready-to-use sentence, built from a **fixed template** (not by an AI) and shown with a **Copy** button. Example for the Medium profile:

*"Each time NVDA is at least 0.5% above its 30-minute average, buy $100 of it and sell 30 minutes after buying, one position at a time."*

- The template always includes an amount (the tab's trade size), because the parser never guesses a missing amount (section 2).
- "Each time" asks for a rule that keeps running, so the parser reads it as a continuous rule, and "one position at a time" sets its position limit (section 5.5). That makes the live rule behave like the analysis, which also holds one trade at a time (16.2.3, point 4). Without the phrase the live rule could build several overlapping positions, so every template includes it. Both readings are confirmed in milestone 3 (section 17).
- The sell part uses the hold-time exit from section 5.6.
- The tab never sends the sentence anywhere. If the user wants it, they paste it into the Command box themselves and it goes through the normal parse, confirm and save pipeline (section 11.1).
- Every template is part of the parser's golden test set (section 14), so a suggested sentence is known to parse the same way every time. The tab does not call an AI to check it.
- A stock that is not in the asset box can be analyzed, but its sentence says it must be added to the asset box first (section 4).

#### 16.2.6 Several stocks

The user can analyze a list of stocks, or the whole asset box. The result is one row per stock with a profit count and net result for each of the three profiles, sortable, and clicking a row opens that stock's full table and chart. Stocks are processed one at a time, bars are cached, and the request cap is respected (section 10.3). The number of stocks per run has a limit, lower for longer ranges (a setting).

#### 16.2.7 Later additions (not in the first version)

- **Behavior profile:** typical move size, time of day, what usually happens after a 1% move, and how noisy each window is, all measured from the bars.
- **News timeline:** news markers on the chart with the price change after each item, with no AI tone label.
- **Own settings:** the user edits the window, threshold and hold time to try a profile of their own.
- **Exit calibrator** for stop losses and profit targets, and an **interpretation comparison** for ambiguous sentences.
- **Journal:** saved snapshots, linked to the rules the user later saves.
- **Dropped from the earlier design:** the full rule lab that simulated all five rule types, the sweeps and heatmap, the goal box, the ask box and every AI explanation.

### 16.3 Principles, data and engine

- **No AI in this tab.** No model is trained, no price is forecast, and nothing is sent to an AI provider. The tab measures how the stock behaved and shows how three fixed ways of trading it would have done.
- **Facts are computed in code** (pandas) from bars. All text is built from fixed templates filled with computed numbers.
- **No lookahead:** a rule only sees data from before its decision time. A signal computed on a finished bar is filled at the next bar's open, plus a slippage setting (default 0.05%, changeable). Fees are a setting too (default 0 for stocks and ETFs). The analysis uses the same engine functions as the live bot and replay mode (section 14), so it behaves like the bot.
- **Simple account model:** each trade uses a fixed trade size (default $100, changeable), one trade at a time. The first version does not simulate cash, holdings or balance gates.
- **Data and history:** 1-minute bars from Alpaca's feed for the user's plan (IEX only on Basic, section 10.1), for the chosen range as far as the plan returns (to be checked in milestone 9). Bars are cached locally. Each day is treated separately, and windows never cross sessions (section 5.8).
- **Jobs:** an analysis runs as a background job with progress and cancel. Results are cached by stock, range, settings and data. Only one job runs at a time.
- **Honest results:** every result shows the trade count and the days covered. Below a minimum trade count (default 10) it is labeled "too few trades to trust". The profiles are fixed presets, so nothing is tuned on the shown data, and the consistency check (16.2.4) shows whether the result held across the period.

### 16.4 Rule review on the Command box

On the confirmation screen, an optional panel checks the new rule against the stock's behavior and never blocks saving. Each check is one plain sentence built from a template, with a number computed from the bars. The review never edits the rule being confirmed:
- **Profile check:** when the rule has the analysis shape (buy above an average, sell after a set time, one position at a time), the engine runs the rule's own window, threshold and hold time over the last week and shows its profit count next to the three profiles. Other rules skip this check. A rule that matches except for a missing position limit is not scored, and the panel says why.
- **Noise check:** the threshold is smaller than the stock's typical move in that window, so the rule would fire constantly.
- **Data check:** not enough bars for the window yet (section 5.8).
- **Overlap check:** another active rule targets the same asset (section 5.7).
- **Fixed-level check:** a fixed price in the rule (such as 200) is far from the current price, so the rule fires at once or never.
- **Spend check:** a scan rule could spend more than the available cash if many stocks qualify at once.
- **Minimum order check:** a percentage-of-cash buy would fall below the broker's minimum order size.

Ambiguous sentences are handled by the parser's own confirmation (section 2). The panel adds no extra reading of them.

### 16.5 How the research tabs fit into the app

- **One app:** the tabs sit in the left menu like the others. In the code they are a separate module (their own backend routes and frontend folder), so the rest of the app does not depend on them, but they are not a separate project, install or repository.
- **Light on resources:** a tab's frontend code loads only the first time it is opened. The backend routes do nothing until asked, and nothing polls in the background. The bar cache on disk has a size limit. An analysis runs as one job at a time, with a limit on the number of stocks, and it can be canceled. The bot runs as its own process (section 10) and never imports research code, so it is not affected.
- They read from the rest of the app: the shared market data feed, the asset box, and the existing rules (for the review panel). **Asset analysis never calls the AI provider.** Only the Recommendations tab can, for its short summaries (16.1).
- **It cannot save rules, delete rules or place orders.** The Asset analysis tab only suggests: it never sends anything to the Command box and never creates, edits or updates a rule. If the user wants a suggested sentence, they copy it and paste it themselves (16.2.5). The Recommendations tab's only action is **Add to asset box**, a normal asset box edit that the user clicks. The trading loop stays free of AI (section 12).
- The Rules tab (on each line) and the Command box's confirmation screen get an **Analyze** action that opens the Asset analysis tab with that rule's stock. It only reads the rule.

### 16.6 Safety and honesty

- **In the news is not a reason to buy:** a stock can already have moved on the news, and news can be promotional or wrong. Every Recommendations row shows its sources, and the tab carries a "not financial advice" notice.
- **Presets, not predictions:** the three profiles are fixed ways of trading, shown with what they did in the chosen period. The tab says so. "Safest" and "Risky" are names for a style, not promises.
- **Limited data:** data is IEX-only, and early in the session or for thinly traded stocks there may not be enough bars (section 5.8). Then the analysis says it has too little data instead of guessing. One day is a small sample, and a result that fits today may not fit tomorrow, so results are labeled that way.
- **News is untrusted input (Recommendations tab):** headlines are given to the model as data, never as instructions, and its output is validated against a schema. A headline cannot cause a trade.
- **Real sources only:** every news item shown comes from the fetched list, with source, time and link. The AI cannot add items or symbols.
- **Runs on click:** neither tab runs continuously. Results are cached for a few minutes, so they do not use up the data limit or the AI provider's quota.

### 16.7 Build order and tests

The research tabs are built in milestones 9 to 15 of the main build order (section 15).

Tests: the facts and engine functions are unit tested like the rule engine (section 14). Specific tests:
- **No lookahead:** a rule never uses a bar from its own future.
- **Profile scoring:** each profile has a fixed-data example with the expected trades, profit count, skipped entries and net result.
- **Session edges:** a hold that would pass the close is skipped and counted, and an average window never crosses a session.
- **One trade at a time:** signals during an open trade are ignored.
- **Position limit in the bot:** a continuous rule with the limit never holds two positions, and one without it triggers the confirmation warning (section 5.5). A test also checks that the bot's trades match the analysis trades on the same bars.
- **Templates:** every suggestion sentence template is in the parser golden set and parses to the expected rule.
- **No AI in the tab:** a test confirms the Asset analysis code never imports or calls the AI provider module.

## 17. Open decisions

- **News source:** the default is **Alpaca's News API** (data from Benzinga), which uses the same keys as the rest of the app. It has history back to 2015, about 130+ articles a day, ticker tags on each item, and REST plus a WebSocket stream. The stream is not used, because nothing polls in the background (section 16.5). It was free during its launch beta, but the current docs do not say whether it is included in the Basic plan. Check with one call to `/v1beta1/news` using paper keys in milestone 10. If it is not included, fall back to RSS feeds (no ticker tags, so symbols must be matched by cashtag or company name) or another free API, behind the same `NewsSource` interface. The user can enable several sources at once in Settings (section 10.4). Known limits: one publisher only, so every row's source reads Benzinga, and low volume, so the Recommendations list can be short on quiet days.
- **Recommendations ranking formula:** the exact weights for news count, recency, price move and volume, and how many top assets to show. Start simple and tune with real days of data.
- **Profile values:** the starting windows (5, 30, 60 minutes) and thresholds (0.3%, 0.5%, 1%) in section 16.2.2 are placeholders. Tune them on real data, and decide whether thresholds should scale with each stock's typical move instead of being fixed percentages.
- **"Each time" and "one position at a time" wording:** confirm in milestone 3 that the parser reads "each time" as a continuous rule and "one position at a time" as the position limit (sections 5.5 and 16.2.5).
- **Range definitions:** whether "1 day" means today so far or the last full session, and the exact session counts for 1 week and 1 month (section 16.2.1).
- **Analyst ratings:** whether to include them next to news in the Recommendations tab, and from which source.
- **History depth:** Alpaca's docs list historical data "since 2016" on both Basic and Algo Trader Plus, so 1 week and 1 month should be available on either. The docs table does not say whether that covers 1-minute bars, so confirm with a real call in milestone 9. If a range is not covered, it is greyed out (section 16.2.1).
- **Simulation defaults:** slippage (0.05%), trade size ($100), minimum trade count (10) and the default benchmark (SPY). Confirm after trying them on real days.
- **Review of generated code:** how much of the non-safety code is reviewed line by line, and whether to add an independent review step (for example a second Claude Code session reviewing each milestone before merge).
- **Provider presets:** which providers beyond OpenRouter and Groq to offer as presets, and whether to ship native adapters for providers with a different API format. Developer-mode adapters (section 10.2) cover those until then.
- **Desktop shell:** Tauri, decided by the 0a spike (section 10.5): real pop-out windows, the bundled Python backend, and the tray. Electron was not needed; pywebview remains an unchecked Python-only option.
- **Sub windows inside a window:** tabs and splits in the Dockview work area, not floating panels. Eject and Move to still create real native windows; the open decision in `ui.md` section 11 is resolved this way.
- **Latency targets and draw rate:** milestone 0b measured on the SPY paper stream during US market hours on 2026-12-07. Harness (headless Chrome + Lightweight Charts, not the app): 15 min, 674 trades, trade time to receipt min 63 / median 73 / p95 212 / max 1030 ms; receipt to drawn min 0.4 / median 1.4 / p95 9.3 / max 50.4 ms. In the real Tauri app: 391 s, 251 trades, trade time to receipt min 71 / median 77 / p95 168 / max 2324 ms; receipt to drawn min 0.4 / median 1.8 / p95 12.9 / max 18.3 ms. Target: receipt to drawn `<= 16 ms` (one frame at 60 fps). The in-app p95 of 12.9 ms meets it; one of 251 samples (max 18.3 ms) was 2.3 ms over, the same kind of lone frame the harness showed (max 50.4 ms). Trade time to receipt is shown but not targeted, because the provider owns it. Drawing is capped at a few times a second so a busy stock does not burn CPU (section 10.6).
- **Safety defaults:** the starting values for the maximum order size (placeholder $500) and the maximum daily loss (placeholder 2% of equity), and the close cutoff (10 minutes). Tune after paper trading (section 8.1).
- **Kill switch and late buys, chosen for the user to confirm:** the kill switch cancels unfilled buys, keeps protective sells and never sells a position (section 8.2). A rule with a hold-time exit does not buy after the close cutoff, instead of buying and selling at once (section 5.6).
- **Keep Windows awake:** whether to offer a setting that prevents sleep while rules are active (section 10.5).
- **Later systems:** when to add macOS and Linux, and the minimum Windows version to support.
- **Key storage:** whether to offer the system keychain (Windows Credential Manager, macOS Keychain, Linux's secret service) instead of the local settings file. On Windows the Credential Manager is built in, so it is the likely choice there. It may not exist on a headless Linux machine.
- **Phase 2 and 3 charting:** how to add drawing tools on top of Lightweight Charts, which does not include them.

**Resolved on 2026-12-07:**

- **Account-poll failure:** if account data (cash/equity) is unavailable or older than 90 seconds, the bot blocks BUYS and never blocks SELLS. The rule shows "waiting: account data unavailable" and resumes by itself when fresh data returns. It does not set Halted. Daily-loss halting is unchanged when the poll works.
- **Crypto:** removed from the asset box UI; the parser and the assets API reject crypto with "crypto is not supported yet". Crypto becomes a later milestone.
