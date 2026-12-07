# Paper-test gate

The gate is about one week (five trading days) of paper running before milestone 6
(`planning.md` section 15). The app keeps everything in
`%APPDATA%\com.tdprt.desktop\TDPRT-data`.

## Before the week

1. Build the release app and its sidecar (see `build.md`).
2. Saved paper key in Settings; Settings shows the Alpaca key and secret saved,
   the trading mode Paper, and the plan Basic (IEX).
3. At least one one-shot rule on a liquid stock. Leave `max_order_size` at 500.
4. There is no `.env` file with exchange keys: Settings is the source. A stale
   `.env` overrides Settings and caused the 2026-12-07 `auth failed` stream.

## Run the bot each session

The app does not start the bot. Start it in a terminal next to the running app,
using the port and token of the running backend (per-start, never saved).

Find the backend sidecar:

```powershell
Get-CimInstance Win32_Process -Filter "name='backend-spike.exe'" |
  Select-Object ProcessId, CommandLine
```

Copy the `--token ...` value from the one that is running, then its port
(`<pid>` is that ProcessId):

```powershell
Get-NetTCPConnection -State Listen |
  Where-Object OwningProcess -eq <pid> | Select-Object LocalPort
```

Start the bot from the repository root. Put the token in the environment, not on
the command line, and append both output streams to `bot.log` in the data folder:

```powershell
$env:TDPRT_PORT  = "<port>"
$env:TDPRT_TOKEN = "<token>"
$data = Join-Path $env:APPDATA "com.tdprt.desktop\TDPRT-data"
python -m bot.main --data-dir $data *>> (Join-Path $data "bot.log")
```

Do not paste the token into a file, a chat or a note. Stop the bot with Ctrl+C.

## Each session

1. Start the app, start the bot, set the state Running, keep the rule active.
2. Let the bot run through the paper session and watch Activity.
3. Before stopping: set the state Paused, then Ctrl+C the bot.
4. Run the checker with the first gate day:

```powershell
python scripts\gate_check.py --since 2026-12-08
```

All seven lines must say PASS. Copy the counts into
`docs/paper-gate-log.md`. Back up `activity.jsonl` (copy, never edit it).

## Crash test

Run at the start of the gate and after any bot change:

```powershell
python scripts\crash_test.py
```

It hard-kills a fake-broker bot at ten points, from before the send to after the
fill, and restarts it. Every run must print PASS: one order at the broker, one
client order ID, the rule executed, no pending order left.

To hand-kill the real bot, watch Activity for `order sent` without `order
filled`, kill the bot process, and start it again. There must be one fill and no
second order. Paper orders fill fast; if you cannot catch one in flight, the
automated run is the evidence.

## Passing the gate

- Five trading days of paper runs with at least one filled order.
- `python scripts\gate_check.py --since <first day>` is 7/7 PASS on the final log.
- `docs/paper-gate-log.md` is filled.
- No duplicate order, no order while paused or halted, no order on stale data,
  no key in `activity.jsonl` or `*.log`.
- If any check fails: stop the gate, fix it, add a regression test, and start a
  new week from the fix. Do not start milestone 6 until it holds.

## What the checker reads

`activity.jsonl`, `pending_orders.json`, `rules.json`, `settings.json`,
`secrets.json` (only to search for the saved key values; it never prints them)
and `*.log` in the data folder. `--since` limits only the quote-age check; the
other checks cover the whole log. It prints counts, rule IDs and file names,
never event data or a key.

Exit codes: `0` all checks pass, `1` a check failed, `2` the data folder is
missing. It cannot see the broker itself; reconcile on each bot start covers a
fill that the app did not log.
