# Hexa CDT

**Compiled Declarative Trading.** Say a trading rule in plain English. It is compiled into a structured rule, and a deterministic bot carries it out. The AI only translates. It never places a trade.

> ⚠️ Not financial advice. Use at your own risk. Paper trading is the default.

<!-- TODO: GIF (about 60 s): type a sentence → confirm the parsed rule → paper order placed → Activity log -->

I was sure a stock would rise but had no idea *when*. I couldn't watch a chart all day, so I asked: why not let my computer wait for me?

> *"If the stock rises at least 1% above its average of the last 45 minutes, invest right away."*

Hexa CDT is the system that understands that sentence and acts on it.

## Status

**v1.0 in progress.** <!-- Keep this line as "in progress" until the v1.0.0 release is tagged -->

- **Sentence → rule:** an AI model of your choice turns your instruction into a structured rule.
- **Confirm first:** the parsed rule is shown back to you in plain words, and nothing is saved until you confirm. If a sentence is unclear, it asks a question instead of guessing.
- **Paper orders:** a deterministic bot watches live market data and places paper orders through the Alpaca API, with a full Activity log. It runs without any AI in the trading loop.
- **Live chart** on Alpaca's stream, drawn within about 13 ms of each trade arriving (95th percentile).
- **Safety by design:** paper trading by default, a maximum order size, a daily loss limit, Pause and a kill switch. When something goes wrong, the bot is designed to do less, not more: it blocks buys first, and sells are never blocked by the size limit.

## Screenshots

![Assets tab with stock prices, mini charts and the paper-trading status bar](./docs/screenshots/assets.png)
*Assets: choose which stocks the bot may trade; the spike charts show paper prices and latency.*

![Rules tab with plain-English sentences, compiled rules and status](./docs/screenshots/rules.png)
*Rules: confirmed sentences appear as plain-language rules with their structured details and status.*

![Rules (Raw) tab showing the read-only machine-readable rule JSON](./docs/screenshots/rules-raw.png)
*Rules (Raw): the machine-readable rules the bot reads, shown read-only.*

## Why "Hexa"

The name comes from the idea behind the next feature: a flat-six engine, where six cylinders fire one after another so no two are ever in the same phase.

## Roadmap

- **Cylindrical trading:** my own scheme, inspired by a flat-six car engine, where the cylinders fire one after another so the engine is rarely without power. Six slots in different phases, and when one asset is sold the money moves into the next one that looks ready to rise, so less money sits idle.
- More rule types: scans, trailing stops, profit targets, rotations and timed schedules.
- Research tabs: news-based recommendations and strategy replay.

The full design is in [`planning.md`](./planning.md).

## Run it

Windows only for now. You need your own Alpaca paper-trading keys and an AI provider key (a free-tier OpenRouter or Groq key works). Paid-plan settings have not been tested on a real paid account.

1. Download the [v0.9.0 pre-release installer](https://github.com/ozain612/HEXA-CDT/releases/tag/v0.9.0) (Windows only), or build it from source. The installer is unsigned: Windows SmartScreen will warn, so choose **More info** then **Run anyway**. Verify your download with [`SHA256SUMS.txt`](https://github.com/ozain612/HEXA-CDT/releases/download/v0.9.0/SHA256SUMS.txt).
2. In **Settings**, add your Alpaca paper keys and your AI provider key.
3. Add a stock to the **asset box**, type a sentence in the **Command** box, check the parsed rule, and confirm it.
4. Watch the **Rules** and **Activity** tabs. Use **Pause** or the **kill switch** at any time.

## Built with

Python · FastAPI · React · TypeScript · Tauri · Alpaca API

Designed with Claude's help and built with Claude Code. The planning document is in the repo.

## Credits

Charts: [TradingView Lightweight Charts](https://github.com/tradingview/lightweight-charts) (Apache-2.0). Market data and paper trading: [Alpaca](https://alpaca.markets/). Other libraries are listed in [`THIRD_PARTY_NOTICES`](./THIRD_PARTY_NOTICES). Hexa CDT is an independent project and is not affiliated with or endorsed by Alpaca, TradingView or Anthropic.

## License

Released under the [MIT License](./LICENSE). Copyright © 2026 Omar Zain Hassan.

*Project by Omar Zain Hassan.*
