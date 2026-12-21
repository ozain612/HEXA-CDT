import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type { PointerEvent as ReactPointerEvent } from "react";
import { invoke } from "@tauri-apps/api/core";
import { emit, listen } from "@tauri-apps/api/event";
import { getCurrentWindow } from "@tauri-apps/api/window";
import {
  DockviewReact,
  themeDark,
  themeLight,
  type DockviewApi,
  type IDockviewPanelProps,
} from "dockview-react";
import "dockview-react/dist/styles/dockview.css";
import {
  CandlestickSeries,
  createChart,
  type IChartApi,
  type ISeriesApi,
  type UTCTimestamp,
} from "lightweight-charts";
import "./App.css";
import { nextCandle, type Candle } from "./candle";
import {
  MENU_BADGE_PATHS,
  countToday,
  getStaleAssets,
  publishStaleAssets,
  subscribeStaleAssets,
} from "./menuBadges";

type WorkspaceKey =
  | "assets"
  | "rules"
  | "rules-raw"
  | "activity"
  | "settings"
  | "recommendations"
  | "analysis";

type Layout = {
  windows: Record<string, WorkspaceKey[]>;
  command_window: string | null;
  command_width: number;
  menu_collapsed: boolean;
};

type Actions = {
  move: (workspace: WorkspaceKey, target: string) => void;
  close: (workspace: WorkspaceKey) => void;
  focus: (workspace: WorkspaceKey) => void;
  reset: () => void;
  restart: () => void;
  ejectCommand: () => void;
  restoreCommand: () => void;
  focusCommand: () => void;
  setCommandWidth: (width: number) => void;
  setMenuCollapsed: (collapsed: boolean) => void;
};

type StreamEvent = {
  type: string;
  source?: string;
  detail?: string;
  banner?: string | null;
  symbol?: string;
  price?: number;
  trade_time_ms?: number;
  sent_ms?: number;
};

type ActivityItem = {
  time: string;
  kind: string;
  message: string;
  data: Record<string, unknown>;
};

let pendingHistoryRule: string | null = null;

function requestHistory(ruleId: string) {
  pendingHistoryRule = ruleId;
  window.dispatchEvent(new Event("tdprt:history"));
}

type BackendSnapshot = {
  bot: { state: "running" | "paused" | "halted"; halt_reason: string | null };
  settings: { trading_mode: "paper" | "live" };
  usage: { calls: number; cap: number };
  account: { cash: number | null; equity: number | null; connected: boolean };
};

const money = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 2,
});

async function backendFetch(path: string, init?: RequestInit) {
  let info = await invoke<{ port: number; token: string } | null>("backend_info");
  for (let tries = 0; !info && tries < 50; tries += 1) {
    await new Promise((resolve) => setTimeout(resolve, 100));
    info = await invoke<{ port: number; token: string } | null>("backend_info");
  }
  if (!info) throw new Error("backend not ready");
  const url = `http://127.0.0.1:${info.port}${path}`;
  const options = {
    ...init,
    headers: {
      "X-TDPRT-Token": info.token,
      ...((init?.headers as Record<string, string> | undefined) ?? {}),
    },
  };
  for (let attempt = 0; ; attempt += 1) {
    try {
      return await fetch(url, options);
    } catch (reason) {
      if (attempt >= 10) throw reason;
      await new Promise((resolve) => setTimeout(resolve, 200));
    }
  }
}

type ShellContextValue = { layout: Layout; actions: Actions; label: string };

const MAIN = "main";
const DOCK_STATE_PREFIX = "tdprt-dockview:";
const FOCUS_WORKSPACE_EVENT = "tdprt:focus-workspace";
const STALE_ASSETS_EVENT = "tdprt:stale-assets";

const WORKSPACES: {
  key: WorkspaceKey;
  title: string;
  group: "Trading" | "Research";
  body: string;
}[] = [
  {
    key: "assets",
    title: "Assets",
    group: "Trading",
    body: "Select which assets the bot may trade. The spike chart shows paper trades and latency.",
  },
  {
    key: "rules",
    title: "Rules",
    group: "Trading",
    body: "Saved rules will appear here, one plain sentence per line.",
  },
  {
    key: "rules-raw",
    title: "Rules (Raw)",
    group: "Trading",
    body: "The machine-readable rules the bot reads, shown read-only.",
  },
  {
    key: "activity",
    title: "Activity",
    group: "Trading",
    body: "The bot's orders, waiting reasons and safety events will appear here.",
  },
  {
    key: "settings",
    title: "Settings",
    group: "Trading",
    body: "Connections, safety limits and trading mode arrive with the settings milestone.",
  },
  {
    key: "recommendations",
    title: "Recommendations",
    group: "Research",
    body: "Today's hot assets, found from the news, arrive with the research module.",
  },
  {
    key: "analysis",
    title: "Asset analysis",
    group: "Research",
    body: "Manual profile backtests arrive with the research module. No AI is used here.",
  },
];

const TRADING = WORKSPACES.filter((item) => item.group === "Trading");
const RESEARCH = WORKSPACES.filter((item) => item.group === "Research");
const ShellContext = createContext<ShellContextValue | null>(null);
const components = { workspace: WorkspacePanel };

function metaFor(key: string) {
  return (
    WORKSPACES.find((item) => item.key === key) ?? {
      key: key as WorkspaceKey,
      title: key,
      group: "Trading" as const,
      body: "Unknown workspace.",
    }
  );
}

function windowLabel() {
  try {
    return getCurrentWindow().label;
  } catch {
    return MAIN;
  }
}

function isExtra(label: string) {
  return label.startsWith("extra-");
}

function windowName(layout: Layout, label: string) {
  if (label === MAIN) return "Main window";
  if (label === layout.command_window) return "Command";
  const keys = layout.windows[label] ?? [];
  if (keys.length === 0) return "Window";
  if (keys.length === 1) return metaFor(keys[0]).title;
  return `${metaFor(keys[0]).title} + ${keys.length - 1}`;
}

function useShell() {
  const value = useContext(ShellContext);
  if (!value) throw new Error("shell context is missing");
  return value;
}

function useBackendStatus() {
  const [status, setStatus] = useState("starting");

  useEffect(() => {
    let alive = true;
    let timer: number | undefined;

    const tick = async () => {
      if (!alive) return;
      try {
        const info = await invoke<{ port: number; token: string } | null>(
          "backend_info",
        );
        if (!alive) return;
        if (!info) {
          setStatus("starting");
        } else {
          const response = await fetch(
            `http://127.0.0.1:${info.port}/health`,
            { headers: { "X-TDPRT-Token": info.token } },
          );
          if (alive) setStatus(response.ok ? "connected" : `error ${response.status}`);
        }
      } catch {
        if (alive) setStatus("unreachable");
      }
      if (alive) timer = window.setTimeout(tick, 1000);
    };

    tick();
    return () => {
      alive = false;
      if (timer) window.clearTimeout(timer);
    };
  }, []);

  return status;
}

function useBackendState() {
  const [snapshot, setSnapshot] = useState<BackendSnapshot | null>(null);
  useEffect(() => {
    let alive = true;
    let timer: number | undefined;
    const tick = async () => {
      if (!alive) return;
      try {
        const response = await backendFetch("/api/state");
        if (alive) setSnapshot(response.ok ? ((await response.json()) as BackendSnapshot) : null);
      } catch {
        if (alive) setSnapshot(null);
      }
      if (alive) timer = window.setTimeout(tick, 1000);
    };
    tick();
    return () => {
      alive = false;
      if (timer) window.clearTimeout(timer);
    };
  }, []);
  return snapshot;
}

function useLayout() {
  const [layout, setLayout] = useState<Layout>({
    windows: {},
    command_window: null,
    command_width: 340,
    menu_collapsed: false,
  });

  useEffect(() => {
    let alive = true;
    let unlisten: (() => void) | undefined;
    invoke<Layout>("layout_state")
      .then((next) => {
        if (alive) setLayout(next);
      })
      .catch(() => undefined);
    (async () => {
      const off = await listen<Layout>("layout-changed", (event) => {
        if (alive) setLayout(event.payload);
      });
      if (!alive) off();
      else unlisten = off;
    })();
    return () => {
      alive = false;
      unlisten?.();
    };
  }, []);

  return layout;
}

function useOsDark() {
  const [dark, setDark] = useState(
    () => window.matchMedia("(prefers-color-scheme: dark)").matches,
  );
  useEffect(() => {
    const query = window.matchMedia("(prefers-color-scheme: dark)");
    const update = () => setDark(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  return dark;
}

function DataSpikeChart() {
  const box = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const candleRef = useRef<Candle | null>(null);
  const [source, setSource] = useState("starting");
  const [detail, setDetail] = useState("");
  const [symbol, setSymbol] = useState("");
  const [receiptMs, setReceiptMs] = useState<number | null>(null);
  const [drawMs, setDrawMs] = useState<number | null>(null);
  const [count, setCount] = useState(0);

  useEffect(() => {
    if (!box.current) return;
    const chart = createChart(box.current, {
      autoSize: true,
      layout: { attributionLogo: true, background: { color: "transparent" }, textColor: "#888" },
      grid: { vertLines: { color: "rgba(128,128,128,0.15)" }, horzLines: { color: "rgba(128,128,128,0.15)" } },
      timeScale: { timeVisible: true, secondsVisible: true },
    });
    const series = chart.addSeries(CandlestickSeries);
    chartRef.current = chart;
    seriesRef.current = series;
    return () => {
      chart.remove();
      chartRef.current = null;
      seriesRef.current = null;
    };
  }, []);

  useEffect(() => {
    let alive = true;
    const controller = new AbortController();
    const run = async () => {
      while (alive) {
        try {
          const info = await invoke<{ port: number; token: string } | null>("backend_info");
          if (!alive) return;
          if (!info) {
            await new Promise((r) => setTimeout(r, 500));
            continue;
          }
          const headers = { "X-TDPRT-Token": info.token };
          const config = await fetch(`http://127.0.0.1:${info.port}/spike/config`, { headers }).then((r) => r.json());
          if (!alive) return;
          if (config.symbol) setSymbol(config.symbol);
          setDetail(config.has_secret ? "Alpaca key+secret configured" : "Alpaca secret missing; using simulated stream");
          const response = await fetch(`http://127.0.0.1:${info.port}/spike/stream`, {
            headers,
            signal: controller.signal,
          });
          if (!response.body) throw new Error("no stream body");
          const reader = response.body.getReader();
          const decoder = new TextDecoder();
          let buffer = "";
          while (alive) {
            const { value, done } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            const parts = buffer.split("\n\n");
            buffer = parts.pop() ?? "";
            for (const part of parts) {
              const line = part.split("\n").find((l) => l.startsWith("data: "));
              if (!line) continue;
              const event = JSON.parse(line.slice(6)) as StreamEvent;
              if (event.type === "status") {
                setSource(event.source ?? "unknown");
                setDetail(event.banner ?? event.detail ?? "");
                continue;
              }
              if (event.type !== "trade" || typeof event.price !== "number") continue;
              const receivedAt = Date.now();
              const tradeTime = event.trade_time_ms ?? receivedAt;
              const receipt = Math.max(0, receivedAt - tradeTime);
              if (event.symbol) setSymbol(event.symbol);
              const next = nextCandle(candleRef.current, event.price, tradeTime);
              candleRef.current = next;
              seriesRef.current?.update(next);
              const drawnAt = performance.now();
              requestAnimationFrame(() => {
                if (!alive) return;
                const draw = Math.max(0, performance.now() - drawnAt);
                setReceiptMs(receipt);
                setDrawMs(draw);
                setCount((n) => n + 1);
                void invoke("latency_log", {
                  line: JSON.stringify({
                    at_ms: Date.now(),
                    symbol: event.symbol ?? null,
                    trade_to_receipt_ms: receipt,
                    receipt_to_draw_ms: Number(draw.toFixed(2)),
                  }),
                }).catch(() => {});
              });
            }
          }
        } catch {
          if (!alive) return;
          setSource("disconnected");
          await new Promise((r) => setTimeout(r, 1000));
        }
      }
    };
    void run();
    return () => {
      alive = false;
      controller.abort();
    };
  }, []);

  return (
    <div className="data-spike">
      <div className="data-spike-meta">
        <span>Source: {source}</span>
        <span>Symbol: {symbol || "--"}</span>
        <span>Trades: {count}</span>
        <span>Trade-to-receipt: {receiptMs === null ? "--" : `${receiptMs} ms`}</span>
        <span>Receipt-to-draw: {drawMs === null ? "--" : `${drawMs.toFixed(1)} ms`}</span>
      </div>
      <p className="data-spike-detail">{detail}</p>
      <div className="chart-box" ref={box} aria-label="Live price chart" />
      <p className="chart-attrib">
        <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer">
          Charting by TradingView
        </a>
        {" · Lightweight Charts (Apache-2.0)"}
      </p>
    </div>
  );
}

async function apiJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await backendFetch(path, init);
  const data = (await response.json().catch(() => ({}))) as { error?: string };
  if (!response.ok) throw new Error(data.error ?? `Request failed (${response.status})`);
  return data as T;
}

type RuleRecord = {
  id: string;
  text: string;
  line?: string;
  type?: string;
  symbol: string;
  mode: string;
  status: string;
  parsed_by?: string | null;
  max_open_positions?: number | null;
  exit?: { type: string; minutes: number } | null;
  condition?: {
    window_minutes?: number;
    window_start_minutes_ago?: number;
    window_end_minutes_ago?: number;
    min_increase_pct: string | number;
    direction?: "above" | "below";
  } | null;
  schedule?: {
    interval_minutes: number;
    buy_count: number;
    buys_done: number;
    skipped?: number;
    next_at?: string | null;
    expires_at?: string | null;
  } | null;
  action: {
    side: string;
    notional_usd?: string | number;
    quantity_shares?: string | number;
  };
};

type ParseReply = {
  status: "ok" | "needs_clarification" | "error";
  question: string;
  message: string;
  rule: RuleRecord | null;
  line: string;
  warning?: string;
};

type AssetRecord = { symbol: string; asset_class: string };
type AssetRow = {
  symbol: string;
  asset_class: string;
  price: number | null;
  age_seconds: number | null;
  source: string | null;
  stale: boolean;
  quantity: number | null;
  avg_entry_price: number | null;
  market_value: number | null;
  unrealized_pl: number | null;
  change_today: number | null;
  change_pct: number | null;
};
type AssetMarket = { mode: string; detail: string; banner: string | null };
type ProviderRecord = {
  id: string;
  name: string;
  base_url: string;
  model: string;
  preset: string | null;
  key_set: boolean;
  key_preview: string;
  definition: Record<string, unknown> | null;
};
type ProvidersReply = {
  providers: ProviderRecord[];
  selected_id: string | null;
  presets: Record<string, { name: string; base_url: string }>;
};
type SettingsReply = {
  plan: string;
  request_cap: number;
  feed: string;
  max_order_size: string;
  max_daily_loss_percent: string;
  trading_mode: string;
  limits_saved: boolean;
  stream_symbol_limit: number | null;
};
type AlpacaReply = {
  key_set: boolean;
  secret_set: boolean;
  paper: boolean;
  key_preview: string;
  account_id: string | null;
  source: string;
  key_conflict: boolean;
};

function RulePreview({ rule, line }: { rule: RuleRecord; line: string }) {
  const condition = rule.condition;
  const window = condition
    ? condition.window_end_minutes_ago
      ? `${condition.window_start_minutes_ago} to ${condition.window_end_minutes_ago}m`
      : `${condition.window_minutes}m`
    : "";
  const detail =
    rule.type === "schedule" && rule.schedule
      ? `every ${rule.schedule.interval_minutes}m \u00b7 ${rule.schedule.buy_count} buys`
      : condition
        ? `window ${window} \u00b7 ${condition.min_increase_pct}% ${condition.direction ?? "above"} \u00b7 ${rule.mode}`
        : rule.mode;
  const quantity = rule.action.quantity_shares;
  const amount =
    quantity !== undefined
      ? `${quantity} ${Number(quantity) === 1 ? "share" : "shares"}`
      : `$${rule.action.notional_usd}`;
  return (
    <div className="rule-preview">
      <strong>{line || rule.text}</strong>
      <span>
        {rule.action.side.toUpperCase()} {amount} {rule.symbol} \u00b7 {detail}
      </span>
    </div>
  );
}

function CommandForm({ compact = false }: { compact?: boolean }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ParseReply | null>(null);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");

  const parse = async () => {
    setBusy(true);
    setError("");
    setSaved("");
    setResult(null);
    try {
      setResult(
        await apiJson<ParseReply>("/api/parse", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text }),
        }),
      );
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "parse failed");
    } finally {
      setBusy(false);
    }
  };

  const confirm = async () => {
    if (!result?.rule) return;
    setBusy(true);
    setError("");
    try {
      await apiJson("/api/rules/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ rule: result.rule, source: "command" }),
      });
      setSaved("Rule saved.");
      setText("");
      setResult(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "save failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="command-form">
      <label className="command-label" htmlFor="command-input">
        Type a command...
      </label>
      <textarea
        id="command-input"
        rows={compact ? 8 : 4}
        placeholder="Buy $100 of NVDA when it is 1% above its 5-minute average."
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
            event.preventDefault();
            void parse();
          }
        }}
      />
      <div className="command-buttons">
        <button type="button" disabled={busy || !text.trim()} onClick={() => void parse()}>
          Parse
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            setText("");
            setResult(null);
            setError("");
            setSaved("");
          }}
        >
          Clear
        </button>
      </div>
      {busy && <p className="muted" aria-live="polite">Working...</p>}
      {saved && <p className="ok">{saved}</p>}
      {error && <p className="error">{error}</p>}
      {result?.status === "needs_clarification" && (
        <p className="question">{result.question}</p>
      )}
      {result?.status === "error" && <p className="error">{result.message}</p>}
      {result?.status === "ok" && result.rule && (
        <div className="confirm-box">
          <p>Save this rule? The old rules keep running until you confirm.</p>
          <RulePreview rule={result.rule} line={result.line} />
          {result.warning && <p className="question">{result.warning}</p>}
          <div className="command-buttons">
            <button type="button" disabled={busy} onClick={() => void confirm()}>
              Save rule
            </button>
            <button type="button" disabled={busy} onClick={() => setResult(null)}>
              Cancel
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function PreviewChart({ symbol }: { symbol: string }) {
  const box = useRef<HTMLDivElement | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!box.current) return;
    setError("");
    setLoading(true);
    const chart = createChart(box.current, {
      autoSize: true,
      layout: {
        attributionLogo: false,
        background: { color: "transparent" },
        textColor: "#888",
      },
      grid: {
        vertLines: { color: "rgba(128,128,128,0.15)" },
        horzLines: { color: "rgba(128,128,128,0.15)" },
      },
      timeScale: { timeVisible: true },
    });
    const series = chart.addSeries(CandlestickSeries);
    let alive = true;
    void apiJson<{
      bars: { start: string; open: number; high: number; low: number; close: number }[];
    }>(`/api/market/bars/${encodeURIComponent(symbol)}?minutes=30`)
      .then((data) => {
        if (!alive) return;
        setLoading(false);
        series.setData(
          data.bars
            .filter((bar) => bar.start)
            .map((bar) => ({
              time: Math.floor(new Date(bar.start).getTime() / 1000) as UTCTimestamp,
              open: bar.open,
              high: bar.high,
              low: bar.low,
              close: bar.close,
            })),
        );
        chart.timeScale().fitContent();
      })
      .catch((reason) => {
        if (!alive) return;
        setLoading(false);
        setError(reason instanceof Error ? reason.message : "bars failed");
      });
    return () => {
      alive = false;
      chart.remove();
    };
  }, [symbol]);

  return (
    <div className="asset-preview">
      {loading && <p className="muted" aria-live="polite">Loading chart...</p>}
      {error && <p className="error">{error}</p>}
      <div
        className="chart-box asset-preview-box"
        ref={box}
        aria-label={`${symbol} preview chart`}
      />
    </div>
  );
}

function AssetsPanel() {
  const [assets, setAssets] = useState<AssetRecord[]>([]);
  const [rows, setRows] = useState<AssetRow[]>([]);
  const [market, setMarket] = useState<AssetMarket | null>(null);
  const [symbol, setSymbol] = useState("");
  const [assetClass, setAssetClass] = useState("stock");
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");

  const loadRows = async () => {
    try {
      const data = await apiJson<{ rows: AssetRow[]; market: AssetMarket }>(
        "/api/assets/rows",
      );
      setRows(data.rows);
      setMarket(data.market);
      const stale = data.rows.filter((row) => row.stale).length;
      publishStaleAssets(stale);
      void emit(STALE_ASSETS_EVENT, stale);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "asset rows failed");
    }
  };

  const load = async () => {
    try {
      const data = await apiJson<{ assets: AssetRecord[] }>("/api/assets");
      setAssets(data.assets);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "asset load failed");
    }
  };

  useEffect(() => {
    void load();
    void loadRows();
    const timer = window.setInterval(() => void loadRows(), 3000);
    return () => window.clearInterval(timer);
  }, []);

  const add = async () => {
    setError("");
    setBusy("Adding asset...");
    try {
      const data = await apiJson<{ assets: AssetRecord[] }>("/api/assets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ symbol, asset_class: assetClass }),
      });
      setAssets(data.assets);
      setSymbol("");
      await loadRows();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "add failed");
    } finally {
      setBusy("");
    }
  };

  const remove = async (item: string) => {
    setBusy(`Removing ${item}...`);
    try {
      const data = await apiJson<{ assets: AssetRecord[] }>(
        `/api/assets/${encodeURIComponent(item)}`,
        { method: "DELETE" },
      );
      setAssets(data.assets);
      if (open === item) setOpen(null);
      await loadRows();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "remove failed");
    } finally {
      setBusy("");
    }
  };

  const banner =
    market && market.banner
      ? market.banner
      : market && market.mode !== "live" && market.mode !== "starting"
        ? market.detail
        : "";

  return (
    <div className="stack">
      <div className="form-row">
        <input
          aria-label="Asset symbol"
          placeholder="NVDA"
          value={symbol}
          onChange={(event) => setSymbol(event.target.value.toUpperCase())}
        />
        <select value={assetClass} onChange={(event) => setAssetClass(event.target.value)}>
          <option value="stock">Stock</option>
        </select>
        <button type="button" disabled={!symbol.trim() || !!busy} onClick={() => void add()}>
          Add asset
        </button>
      </div>
      {busy && <p className="muted" aria-live="polite">{busy}</p>}
      {error && <p className="error">{error}</p>}
      {banner && <p className="banner">{banner}</p>}
      {assets.length === 0 ? (
        <p>Add an asset before saving a rule for it.</p>
      ) : (
        <div className="assets-scroll">
          <table className="assets-table">
            <thead>
              <tr>
                <th>Symbol</th>
                <th>Price</th>
                <th>Age</th>
                <th>Qty</th>
                <th>Avg buy</th>
                <th>Value</th>
                <th>Unrealized P/L</th>
                <th>Today</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <AssetRowView
                  key={row.symbol}
                  row={row}
                  open={open === row.symbol}
                  onToggle={() => setOpen(open === row.symbol ? null : row.symbol)}
                  onRemove={() => void remove(row.symbol)}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
      {open && <PreviewChart symbol={open} />}
      <DataSpikeChart />
    </div>
  );
}

function AssetRowView({
  row,
  open,
  onToggle,
  onRemove,
}: {
  row: AssetRow;
  open: boolean;
  onToggle: () => void;
  onRemove: () => void;
}) {
  const age =
    row.price === null || row.age_seconds === null
      ? "no trades"
      : row.age_seconds > 90
        ? `quiet ${Math.round(row.age_seconds)}s`
        : `${row.age_seconds.toFixed(1)}s`;
  const plClass =
    row.unrealized_pl === null ? "" : row.unrealized_pl >= 0 ? "pl-up" : "pl-down";
  const todayClass =
    row.change_today === null ? "" : row.change_today >= 0 ? "pl-up" : "pl-down";

  return (
    <tr className={row.stale ? "asset-stale" : undefined}>
      <td>
        <strong>{row.symbol}</strong> <span className="muted">{row.asset_class}</span>
      </td>
      <td>{row.price === null ? "--" : row.price.toFixed(2)}</td>
      <td>
        {age}
        {row.source === "delayed" && <span className="tag">delayed</span>}
      </td>
      <td>{row.quantity === null ? "--" : row.quantity.toString()}</td>
      <td>{row.avg_entry_price === null ? "--" : row.avg_entry_price.toFixed(2)}</td>
      <td>{row.market_value === null ? "--" : `$${row.market_value.toFixed(2)}`}</td>
      <td className={plClass}>
        {row.unrealized_pl === null ? "--" : `$${row.unrealized_pl.toFixed(2)}`}
      </td>
      <td className={todayClass}>
        {row.change_today === null
          ? "--"
          : `${row.change_today >= 0 ? "+" : ""}${row.change_today.toFixed(2)}`}
        {row.change_pct === null ? "" : ` (${row.change_pct.toFixed(2)}%)`}
      </td>
      <td>
        <button type="button" onClick={onToggle}>
          {open ? "Hide" : "Chart"}
        </button>
        <button type="button" onClick={onRemove}>
          Remove
        </button>
      </td>
    </tr>
  );
}


function RulesPanel() {
  const { layout, actions, label } = useShell();
  const [rules, setRules] = useState<RuleRecord[]>([]);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [pending, setPending] = useState<{
    rule: RuleRecord;
    line: string;
    warning?: string;
  } | null>(null);
  const [newText, setNewText] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = async () => {
    try {
      const data = await apiJson<{ rules: RuleRecord[] }>("/api/rules");
      setRules(data.rules);
      setDrafts({});
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "rules load failed");
    }
  };
  useEffect(() => {
    void load();
  }, []);

  useEffect(() => {
    if (Object.keys(drafts).length > 0) return;
    const timer = window.setInterval(() => void load(), 2000);
    return () => window.clearInterval(timer);
  }, [drafts]);

  const parse = async (text: string, ruleId?: string) => {
    setBusy(true);
    setError("");
    setPending(null);
    try {
      const data = await apiJson<ParseReply>("/api/parse", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, rule_id: ruleId }),
      });
      if (data.status === "ok" && data.rule) {
        setPending({ rule: data.rule, line: data.line, warning: data.warning });
      } else {
        setError(data.question || data.message || "could not parse");
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "parse failed");
    } finally {
      setBusy(false);
    }
  };

  const confirm = async () => {
    if (!pending) return;
    setBusy(true);
    try {
      await apiJson("/api/rules/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ rule: pending.rule, source: "rules" }),
      });
      setPending(null);
      setNewText("");
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "save failed");
    } finally {
      setBusy(false);
    }
  };

  const remove = async (ruleId: string) => {
    setBusy(true);
    try {
      await apiJson(`/api/rules/${encodeURIComponent(ruleId)}`, { method: "DELETE" });
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "delete failed");
    } finally {
      setBusy(false);
    }
  };

  const rearm = async (rule: RuleRecord, confirm = false) => {
    setError("");
    setBusy(true);
    try {
      const response = await backendFetch(
        `/api/rules/${encodeURIComponent(rule.id)}/rearm`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ confirm }),
        },
      );
      const data = (await response.json().catch(() => ({}))) as {
        error?: string;
        needs_confirm?: boolean;
      };
      if (!response.ok) {
        if (data.needs_confirm && window.confirm(data.error ?? "Re-arm this rule?")) {
          await rearm(rule, true);
          return;
        }
        throw new Error(data.error || "re-arm failed");
      }
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "re-arm failed");
    } finally {
      setBusy(false);
    }
  };

  const showHistory = (ruleId: string) => {
    requestHistory(ruleId);
    const open = Object.keys(layout.windows).find((window) =>
      layout.windows[window]?.includes("activity"),
    );
    if (open) actions.focus("activity");
    else actions.move("activity", label);
  };

  return (
    <div className="stack">
      <div className="form-row">
        <input
          aria-label="New rule"
          placeholder="New rule sentence"
          value={newText}
          onChange={(event) => setNewText(event.target.value)}
        />
        <button
          type="button"
          disabled={busy || !newText.trim()}
          onClick={() => void parse(newText)}
        >
          Parse new rule
        </button>
      </div>
      {busy && <p className="muted" aria-live="polite">Working...</p>}
      {error && <p className="error">{error}</p>}
      {pending && (
        <div className="confirm-box">
          <p>Only this changed line will replace the old rule after you confirm.</p>
          <RulePreview rule={pending.rule} line={pending.line} />
          {pending.warning && <p className="question">{pending.warning}</p>}
          <div className="command-buttons">
            <button type="button" disabled={busy} onClick={() => void confirm()}>
              Confirm
            </button>
            <button type="button" disabled={busy} onClick={() => setPending(null)}>
              Cancel
            </button>
          </div>
        </div>
      )}
      {rules.length === 0 ? (
        <p>No saved rules. Type one in the Command box or above.</p>
      ) : (
        <ul className="rule-list">
          {rules.map((rule) => {
            const original = rule.text || rule.line || "";
            const draft = drafts[rule.id] ?? original;
            const changed = draft !== original;
            return (
              <li
                key={rule.id}
                className={
                  rule.status === "executed"
                    ? "rule-executed"
                    : rule.status === "failed"
                      ? "rule-failed"
                      : ""
                }
              >
                <span className={`side ${rule.action.side}`}>
                  {rule.action.side.toUpperCase()}
                </span>
                <div className="rule-line">
                  <input
                    aria-label={`Edit rule ${rule.id}`}
                    value={draft}
                    onChange={(event) =>
                      setDrafts((current) => ({
                        ...current,
                        [rule.id]: event.target.value,
                      }))
                    }
                  />
                  <small>
                    {rule.status} · {rule.parsed_by || "manual"} · {rule.id}
                  </small>
                </div>
                <div className="row-actions">
                  <button
                    type="button"
                    disabled={busy || !changed || !draft.trim()}
                    onClick={() => void parse(draft, rule.id)}
                  >
                    Update
                  </button>
                  {(rule.status === "executed" || rule.status === "failed") && (
                    <button type="button" onClick={() => void rearm(rule)}>
                      Re-arm
                    </button>
                  )}
                  <button type="button" onClick={() => showHistory(rule.id)}>
                    History
                  </button>
                  <button type="button" onClick={() => void remove(rule.id)}>
                    Delete
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

const ACTIVITY_KINDS = ["", "orders", "rule", "waiting", "safety", "error"];

function ActivityPanel() {
  const [kind, setKind] = useState("");
  const [rule, setRule] = useState(pendingHistoryRule ?? "");
  const [symbol, setSymbol] = useState("");
  const [text, setText] = useState("");
  const [items, setItems] = useState<ActivityItem[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState(false);

  const load = async () => {
    setBusy(true);
    try {
      const params = new URLSearchParams({ limit: "200" });
      if (kind) params.set("kind", kind);
      if (rule.trim()) params.set("rule", rule.trim());
      if (symbol.trim()) params.set("symbol", symbol.trim());
      if (text.trim()) params.set("q", text.trim());
      const data = await apiJson<{ items: ActivityItem[] }>(`/api/activity?${params}`);
      setItems(data.items);
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "activity load failed");
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    pendingHistoryRule = null;
    const handler = () => {
      setRule(pendingHistoryRule ?? "");
      pendingHistoryRule = null;
    };
    window.addEventListener("tdprt:history", handler);
    return () => window.removeEventListener("tdprt:history", handler);
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 200);
    return () => window.clearTimeout(timer);
  }, [kind, rule, symbol, text]);

  useEffect(() => {
    const timer = window.setInterval(() => void load(), 2000);
    return () => window.clearInterval(timer);
  }, [kind, rule, symbol, text]);

  const exportAs = async (format: "csv" | "json") => {
    setExporting(true);
    try {
      const params = new URLSearchParams({ format });
      if (kind) params.set("kind", kind);
      if (rule.trim()) params.set("rule", rule.trim());
      if (symbol.trim()) params.set("symbol", symbol.trim());
      if (text.trim()) params.set("q", text.trim());
      const response = await backendFetch(`/api/activity/export?${params}`);
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `activity.${format}`;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "export failed");
    } finally {
      setExporting(false);
    }
  };

  return (
    <div className="stack">
      <div className="form-row">
        <select
          aria-label="Activity type"
          value={kind}
          onChange={(event) => setKind(event.target.value)}
        >
          {ACTIVITY_KINDS.map((item) => (
            <option key={item || "all"} value={item}>
              {item || "All types"}
            </option>
          ))}
        </select>
        <input
          aria-label="Filter by rule"
          placeholder="Rule id"
          value={rule}
          onChange={(event) => setRule(event.target.value)}
        />
        <input
          aria-label="Filter by symbol"
          placeholder="Symbol"
          value={symbol}
          onChange={(event) => setSymbol(event.target.value.toUpperCase())}
        />
        <input
          aria-label="Search activity"
          placeholder="Search"
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
      </div>
      <div className="command-buttons">
        <button type="button" disabled={busy} onClick={() => void load()}>
          Refresh
        </button>
        <button type="button" disabled={exporting} onClick={() => void exportAs("csv")}>
          Export CSV
        </button>
        <button type="button" disabled={exporting} onClick={() => void exportAs("json")}>
          Export JSON
        </button>
      </div>
      {exporting && <p className="muted" aria-live="polite">Exporting...</p>}
      {error && <p className="error">{error}</p>}
      {items.length === 0 ? (
        <p>No entries.</p>
      ) : (
        <ul className="plain-list activity-list">
          {items
            .slice()
            .reverse()
            .map((item, index) => (
              <li key={`${item.time}-${index}`}>
                <strong>{item.kind}</strong> {item.message}
                <small>
                  {" "}
                  {new Date(item.time).toLocaleString()} · {JSON.stringify(item.data)}
                </small>
              </li>
            ))}
        </ul>
      )}
    </div>
  );
}

function RulesRawPanel() {
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = async () => {
    setBusy(true);
    try {
      setText((await apiJson<{ text: string }>("/api/rules/raw")).text);
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "raw load failed");
    } finally {
      setBusy(false);
    }
  };
  useEffect(() => {
    void load();
  }, []);

  return (
    <div className="stack">
      <div className="command-buttons">
        <button type="button" disabled={busy} onClick={() => void load()}>
          Refresh
        </button>
        <span>Read-only. The bot reads this file.</span>
      </div>
      {busy && <p className="muted" aria-live="polite">Loading raw rules...</p>}
      {error && <p className="error">{error}</p>}
      <pre className="raw-rules">{text}</pre>
    </div>
  );
}

function SettingsPanel() {
  const [settings, setSettings] = useState<SettingsReply | null>(null);
  const [alpaca, setAlpaca] = useState<AlpacaReply | null>(null);
  const [providers, setProviders] = useState<ProvidersReply | null>(null);
  const [selected, setSelected] = useState("");
  const [form, setForm] = useState({
    id: "",
    name: "",
    base_url: "",
    api_key: "",
    model: "",
    definition: "",
  });
  const [models, setModels] = useState<string[]>([]);
  const [notes, setNotes] = useState<Record<string, { text: string; kind: "ok" | "error" | "busy" }>>({});
  const [loadError, setLoadError] = useState("");
  const [maxOrder, setMaxOrder] = useState("500");
  const [maxLoss, setMaxLoss] = useState("2");

  const note = (section: string, text: string, kind: "ok" | "error" | "busy" = "ok") =>
    setNotes((current) => ({ ...current, [section]: { text, kind } }));
  const clearNote = (section: string) =>
    setNotes((current) => {
      const next = { ...current };
      delete next[section];
      return next;
    });
  const showNote = (section: string) => {
    const item = notes[section];
    if (!item) return null;
    return (
      <p
        className={item.kind === "error" ? "error" : item.kind === "busy" ? "muted" : "ok"}
        aria-live="polite"
      >
        {item.text}
      </p>
    );
  };

  const load = async () => {
    try {
      const [nextSettings, nextAlpaca, nextProviders] = await Promise.all([
        apiJson<SettingsReply>("/api/settings"),
        apiJson<AlpacaReply>("/api/connections/alpaca"),
        apiJson<ProvidersReply>("/api/ai/providers"),
      ]);
      setSettings(nextSettings);
      setMaxOrder(nextSettings.max_order_size);
      setMaxLoss(nextSettings.max_daily_loss_percent);
      setAlpaca(nextAlpaca);
      setProviders(nextProviders);
      setSelected(nextProviders.selected_id ?? "");
      setLoadError("");
    } catch (reason) {
      setLoadError(reason instanceof Error ? reason.message : "settings load failed");
    }
  };
  useEffect(() => {
    void load();
  }, []);

  useEffect(() => {
    const current = providers?.providers.find((item) => item.id === selected);
    if (!current) return;
    setForm({
      id: current.id,
      name: current.name,
      base_url: current.base_url,
      api_key: "",
      model: current.model,
      definition: current.definition ? JSON.stringify(current.definition, null, 2) : "",
    });
    setModels([]);
  }, [selected, providers]);

  const saveSettings = async (section: string, body: Record<string, unknown>) => {
    note(section, "Saving settings...", "busy");
    try {
      setSettings(
        await apiJson<SettingsReply>("/api/settings", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }),
      );
      note(section, "Settings saved.");
    } catch (reason) {
      note(section, reason instanceof Error ? reason.message : "settings save failed", "error");
    }
  };

  const saveAlpaca = async () => {
    note("alpaca", "Saving Alpaca keys...", "busy");
    try {
      const next = await apiJson<AlpacaReply>("/api/connections/alpaca", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          key_id: (document.getElementById("alpaca-key") as HTMLInputElement).value,
          secret: (document.getElementById("alpaca-secret") as HTMLInputElement).value,
          paper: (document.getElementById("alpaca-paper") as HTMLInputElement).checked,
        }),
      });
      setAlpaca(next);
      note("alpaca", "Alpaca connection saved.");
    } catch (reason) {
      note("alpaca", reason instanceof Error ? reason.message : "Alpaca save failed", "error");
    }
  };

  const changeMode = async (mode: "paper" | "live") => {
    const typed =
      mode === "live" ? window.prompt("Type LIVE to confirm live mode.") ?? "" : "";
    const accountId =
      mode === "live" ? window.prompt("Account ID shown in the account bar.") ?? "" : "";
    note("safety", `Switching to ${mode}...`, "busy");
    try {
      await apiJson("/api/trading-mode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode, typed, account_id: accountId }),
      });
      note("safety", `Trading mode: ${mode}.`);
      await load();
    } catch (reason) {
      note("safety", reason instanceof Error ? reason.message : "mode change failed", "error");
    }
  };

  const saveProvider = async () => {
    note("provider", "Saving provider...", "busy");
    try {
      let definition: Record<string, unknown> | null = null;
      if (form.definition.trim()) {
        definition = JSON.parse(form.definition);
      }
      const next = await apiJson<ProvidersReply>("/api/ai/providers", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          id: form.id || null,
          name: form.name,
          base_url: form.base_url,
          api_key: form.api_key ? form.api_key : form.id ? null : "",
          model: form.model,
          definition,
        }),
      });
      setProviders(next);
      setSelected(next.selected_id ?? "");
      note("provider", "AI provider saved.");
    } catch (reason) {
      note("provider", reason instanceof Error ? reason.message : "provider save failed", "error");
    }
  };

  const loadModels = async () => {
    if (!selected) return;
    note("provider", "Loading models...", "busy");
    try {
      const data = await apiJson<{ models: string[] }>(
        `/api/ai/providers/${encodeURIComponent(selected)}/models`,
        { method: "POST" },
      );
      setModels(data.models);
      note("provider", `Loaded ${data.models.length} models.`);
    } catch (reason) {
      note("provider", reason instanceof Error ? reason.message : "model load failed", "error");
    }
  };

  const testProvider = async () => {
    if (!selected) return;
    note("provider", "Testing provider...", "busy");
    try {
      const data = await apiJson<{ ok: boolean; mode: string | null }>(
        `/api/ai/providers/${encodeURIComponent(selected)}/test`,
        { method: "POST" },
      );
      note(
        "provider",
        data.ok ? `Provider works (${data.mode}).` : "Provider test failed.",
        data.ok ? "ok" : "error",
      );
    } catch (reason) {
      note("provider", reason instanceof Error ? reason.message : "provider test failed", "error");
    }
  };

  const runParserTests = async () => {
    if (!selected) return;
    if (!window.confirm("Run 5 parser tests? This uses the provider request quota.")) {
      return;
    }
    note("provider", "Running parser tests...", "busy");
    try {
      const data = await apiJson<{ passed: number; total: number }>(
        `/api/ai/providers/${encodeURIComponent(selected)}/parser-tests`,
        { method: "POST" },
      );
      note("provider", `Parser tests: ${data.passed}/${data.total} passed.`);
    } catch (reason) {
      note("provider", reason instanceof Error ? reason.message : "parser tests failed", "error");
    }
  };

  const removeProvider = async () => {
    if (!selected) return;
    note("provider", "Removing provider...", "busy");
    try {
      const next = await apiJson<ProvidersReply>(
        `/api/ai/providers/${encodeURIComponent(selected)}`,
        { method: "DELETE" },
      );
      setProviders(next);
      setSelected(next.selected_id ?? "");
      note("provider", "Provider removed.");
    } catch (reason) {
      note("provider", reason instanceof Error ? reason.message : "remove failed", "error");
    }
  };

  const selectProvider = async (id: string) => {
    setSelected(id);
    clearNote("provider");
    try {
      const next = await apiJson<ProvidersReply>(
        `/api/ai/providers/${encodeURIComponent(id)}/select`,
        { method: "POST" },
      );
      setProviders(next);
    } catch (reason) {
      note("provider", reason instanceof Error ? reason.message : "select failed", "error");
    }
  };

  const testDefinition = async () => {
    note("provider", "Testing definition...", "busy");
    try {
      const definition = JSON.parse(form.definition);
      const result = await apiJson<{ ok: boolean; text: string; request: object }>(
        "/api/ai/definition/test",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            definition,
            api_key: form.api_key,
            model: form.model,
          }),
        },
      );
      note("provider", `Definition works. Reply: ${result.text.slice(0, 120)}`);
    } catch (reason) {
      note("provider", reason instanceof Error ? reason.message : "definition test failed", "error");
    }
  };

  return (
    <div className="stack settings-stack">
      {loadError && <p className="error">{loadError}</p>}

      <section className="card">
        <h3>Safety and trading mode</h3>
        <div className="form-row">
          <label>
            Max order size
            <input value={maxOrder} onChange={(event) => setMaxOrder(event.target.value)} />
          </label>
          <label>
            Max daily loss %
            <input value={maxLoss} onChange={(event) => setMaxLoss(event.target.value)} />
          </label>
          <button
            type="button"
            onClick={() =>
              void saveSettings("safety", {
                max_order_size: maxOrder,
                max_daily_loss_percent: maxLoss,
              })
            }
          >
            Save limits
          </button>
        </div>
        <p>
          Mode: <strong>{settings?.trading_mode.toUpperCase() ?? "--"}</strong> · limits{" "}
          {settings?.limits_saved ? "saved" : "not saved"}
        </p>
        <div className="command-buttons">
          <button type="button" onClick={() => void changeMode("paper")}>
            Paper
          </button>
          <button type="button" onClick={() => void changeMode("live")}>
            Live (needs saved live key, limits, typed LIVE)
          </button>
        </div>
        {showNote("safety")}
      </section>

      <section className="card">
        <h3>Plan and request cap</h3>
        <div className="form-row">
          <select
            value={settings?.plan ?? "basic"}
            onChange={(event) => void saveSettings("plan", { plan: event.target.value })}
          >
            <option value="basic">Basic</option>
            <option value="algo_trader_plus">Algo Trader Plus</option>
          </select>
          <span>
            Feed: {settings?.feed ?? "--"} · cap {settings?.request_cap ?? "--"}/min · symbols{" "}
            {settings?.stream_symbol_limit ?? "unlimited"}
          </span>
        </div>
        {showNote("plan")}
      </section>

      <section className="card">
        <h3>Alpaca connection</h3>
        <p>
          Key: {alpaca?.key_preview ?? "not set"} · Secret:{" "}
          {alpaca?.secret_set ? "saved" : "not set"} ·{" "}
          {alpaca?.paper ? "paper" : "live"}
        </p>
        <p>
          Source: {alpaca?.source ?? "not set"}
          {alpaca?.key_conflict
            ? " — the .env file has a different key. The saved Settings key is used; remove the .env key to silence this."
            : ""}
        </p>
        {alpaca?.key_conflict ? (
          <p className="error">
            Warning: Alpaca keys in the .env file and in Settings differ. Settings wins.
          </p>
        ) : null}
        <div className="form-row">
          <input id="alpaca-key" placeholder="Key ID (leave blank to keep)" />
          <input id="alpaca-secret" type="password" placeholder="Secret (leave blank to keep)" />
          <label className="inline">
            <input id="alpaca-paper" type="checkbox" defaultChecked /> Paper
          </label>
          <button type="button" onClick={() => void saveAlpaca()}>
            Save Alpaca keys
          </button>
        </div>
        {showNote("alpaca")}
        <small>Keys are stored locally, shown masked, and never sent back.</small>
      </section>

      <section className="card">
        <h3>AI provider</h3>
        <div className="form-row">
          <select value={selected} onChange={(event) => void selectProvider(event.target.value)}>
            <option value="">No provider</option>
            {providers?.providers.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name} ({item.key_preview})
              </option>
            ))}
          </select>
          <button type="button" onClick={() => setForm({ id: "", name: "", base_url: "", api_key: "", model: "", definition: "" })}>
            Add provider
          </button>
          <button type="button" disabled={!selected} onClick={() => void removeProvider()}>
            Remove
          </button>
        </div>
        <div className="command-buttons">
          {Object.entries(providers?.presets ?? {}).map(([key, preset]) => (
            <button
              key={key}
              type="button"
              onClick={() =>
                setForm((current) => ({
                  ...current,
                  name: preset.name,
                  base_url: preset.base_url,
                }))
              }
            >
              {preset.name}
            </button>
          ))}
        </div>
        <div className="form-grid">
          <label>
            Name
            <input value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} />
          </label>
          <label>
            Base URL
            <input value={form.base_url} onChange={(event) => setForm({ ...form, base_url: event.target.value })} />
          </label>
          <label>
            API key
            <input
              type="password"
              value={form.api_key}
              onChange={(event) => setForm({ ...form, api_key: event.target.value })}
              placeholder={form.id ? "leave blank to keep saved key" : "optional on localhost"}
            />
          </label>
          <label>
            Model
            <input value={form.model} onChange={(event) => setForm({ ...form, model: event.target.value })} />
          </label>
          <label>
            Models
            <select value={form.model} onChange={(event) => setForm({ ...form, model: event.target.value })}>
              <option value="">choose a loaded model</option>
              {models.map((model) => (
                <option key={model} value={model}>
                  {model}
                </option>
              ))}
            </select>
          </label>
          <label>
            API definition (JSON, declarative, never code)
            <textarea
              rows={6}
              value={form.definition}
              onChange={(event) => setForm({ ...form, definition: event.target.value })}
            />
          </label>
        </div>
        <div className="command-buttons">
          <button type="button" onClick={() => void saveProvider()}>
            Save provider
          </button>
          <button type="button" disabled={!selected} onClick={() => void loadModels()}>
            Load models
          </button>
          <button type="button" disabled={!selected} onClick={() => void testProvider()}>
            Test
          </button>
          <button type="button" disabled={!selected} onClick={() => void runParserTests()}>
            Run parser tests
          </button>
          <button type="button" disabled={!form.definition.trim()} onClick={() => void testDefinition()}>
            Test definition
          </button>
        </div>
        {showNote("provider")}
        <small>
          Rule sentences are sent to this provider. A provider on localhost stays on this
          machine. The key is stored locally and never sent back to the UI.
        </small>
      </section>
    </div>
  );
}

function WorkspaceContent({ workspace }: { workspace: WorkspaceKey }) {
  const { layout, actions, label } = useShell();
  const meta = metaFor(workspace);
  const [error, setError] = useState("");
  const canMoveToMain = label !== MAIN;
  const aloneInExtra = isExtra(label) && (layout.windows[label]?.length ?? 0) === 1;

  const run = (operation: () => void) => {
    setError("");
    operation();
  };

  return (
    <section className="workspace">
      <div className="workspace-header">
        <h2>{meta.title}</h2>
        <div className="workspace-actions">
          {canMoveToMain && (
            <select
              aria-label={`Move ${meta.title} to`}
              value=""
              onChange={(event) => {
                const target = event.target.value;
                if (target) run(() => actions.move(workspace, target));
              }}
            >
              <option value="">Move to</option>
              <option value={MAIN}>Main window</option>
              <option value="new">New window</option>
            </select>
          )}
          <button
            type="button"
            disabled={aloneInExtra}
            title={aloneInExtra ? "already alone in its window" : "Eject"}
            onClick={() => run(() => actions.move(workspace, "new"))}
          >
            Eject
          </button>
        </div>
      </div>
      <p>{meta.body}</p>
      {workspace === "assets" && <AssetsPanel />}
      {workspace === "rules" && <RulesPanel />}
      {workspace === "rules-raw" && <RulesRawPanel />}
      {workspace === "activity" && <ActivityPanel />}
      {workspace === "settings" && <SettingsPanel />}
      {error && <p className="error">{error}</p>}
    </section>
  );
}

function WorkspacePanel(props: IDockviewPanelProps<{ workspace: WorkspaceKey }>) {
  return <WorkspaceContent workspace={props.params.workspace} />;
}

function WorkArea({
  label,
  dark,
  onActiveChange,
}: {
  label: string;
  dark: boolean;
  onActiveChange?: (workspace: WorkspaceKey | null) => void;
}) {
  const { layout, actions } = useShell();
  const [api, setApi] = useState<DockviewApi | null>(null);
  const workspaces = layout.windows[label] ?? [];
  const workspaceKey = workspaces.join(",");

  useEffect(() => {
    if (!api) return;
    const key = `${DOCK_STATE_PREFIX}${label}`;
    const saved = localStorage.getItem(key);
    if (saved) {
      try {
        api.fromJSON(JSON.parse(saved));
      } catch {
        localStorage.removeItem(key);
      }
    }
    let timer: number | undefined;
    const disposable = api.onDidLayoutChange(() => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        localStorage.setItem(key, JSON.stringify(api.toJSON()));
      }, 300);
    });
    return () => {
      window.clearTimeout(timer);
      disposable.dispose();
    };
  }, [api, label]);

  useEffect(() => {
    if (!api) return;
    const desired = new Set(workspaces);
    for (const panel of [...api.panels]) {
      if (!desired.has(panel.id as WorkspaceKey)) api.removePanel(panel);
    }
    workspaces.forEach((workspace, index) => {
      if (api.getPanel(workspace)) return;
      const base = {
        id: workspace,
        component: "workspace",
        title: metaFor(workspace).title,
        params: { workspace },
      };
      if (index === 0) api.addPanel(base);
      else api.addPanel({ ...base, position: { referencePanel: workspaces[0] } });
    });
  }, [api, workspaceKey]);

  useEffect(() => {
    if (!api || !onActiveChange) return;
    const report = () =>
      onActiveChange(
        (api.activePanel?.params as { workspace?: WorkspaceKey } | undefined)?.workspace ?? null,
      );
    report();
    const changes = [
      api.onDidActivePanelChange(report),
      api.onDidAddPanel(report),
      api.onDidRemovePanel(report),
    ];
    return () => changes.forEach((change) => change.dispose());
  }, [api, onActiveChange]);

  useEffect(() => {
    if (!api) return;
    let alive = true;
    let unlisten: (() => void) | undefined;
    listen<WorkspaceKey>(FOCUS_WORKSPACE_EVENT, (event) => {
      if (alive) api.getPanel(event.payload)?.api.setActive();
    }).then((off) => {
      if (alive) unlisten = off;
      else off();
    });
    return () => {
      alive = false;
      unlisten?.();
    };
  }, [api]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!event.ctrlKey && !event.metaKey) return;
      if (/^[1-7]$/.test(event.key)) {
        event.preventDefault();
        const workspace = WORKSPACES[Number(event.key) - 1].key;
        const open = Object.entries(layout.windows).find(([, keys]) =>
          keys.includes(workspace),
        )?.[0];
        if (open) {
          actions.focus(workspace);
          void emit(FOCUS_WORKSPACE_EVENT, workspace);
        } else {
          actions.move(workspace, label);
        }
        return;
      }
      if (event.key.toLowerCase() === "w") {
        event.preventDefault();
        const workspace = (api?.activePanel?.params as { workspace?: WorkspaceKey } | undefined)
          ?.workspace;
        if (workspace) actions.close(workspace);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [api, actions, label, layout]);

  return (
    <div className="work-area">
      <DockviewReact
        theme={dark ? themeDark : themeLight}
        components={components}
        onReady={(event) => setApi(event.api)}
      />
    </div>
  );
}

function CommandPanel({ own = false }: { own?: boolean }) {
  const { actions } = useShell();
  return (
    <section className={`command-panel${own ? " own" : ""}`}>
      <div className="command-header">
        <h2>Command</h2>
        <button
          type="button"
          aria-label={own ? "Bring back command" : "Eject command"}
          onClick={() => (own ? actions.restoreCommand() : actions.ejectCommand())}
        >
          {own ? "Bring back" : "Eject"}
        </button>
      </div>
      <CommandForm compact={own} />
    </section>
  );
}

function CommandColumn({ ejected }: { ejected: boolean }) {
  const { layout, actions } = useShell();
  const [dragWidth, setDragWidth] = useState<number | null>(null);
  const widthRef = useRef<number | null>(null);
  const width = dragWidth ?? layout.command_width;

  useEffect(() => {
    setDragWidth(null);
  }, [layout.command_width]);

  const startResize = (event: ReactPointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    const move = (moveEvent: PointerEvent) => {
      const next = Math.max(
        240,
        Math.min(640, Math.round(window.innerWidth - moveEvent.clientX - 8)),
      );
      widthRef.current = next;
      setDragWidth(next);
    };
    const stop = () => {
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", stop);
      if (widthRef.current !== null) actions.setCommandWidth(widthRef.current);
      widthRef.current = null;
    };
    document.addEventListener("pointermove", move);
    document.addEventListener("pointerup", stop);
  };

  return (
    <>
      <div
        className="command-splitter"
        role="separator"
        aria-orientation="vertical"
        onPointerDown={startResize}
      />
      <aside className="command-column" style={{ width }}>
        {ejected ? (
          <div className="command-placeholder">
            <p>Command is in its own window.</p>
            <button
              type="button"
              aria-label="Bring back command"
              onClick={() => actions.restoreCommand()}
            >
              Bring back
            </button>
          </div>
        ) : (
          <CommandPanel />
        )}
      </aside>
    </>
  );
}

function AccountBar({
  compact = false,
  snapshot,
}: {
  compact?: boolean;
  snapshot: BackendSnapshot | null;
}) {
  const state = snapshot?.bot.state ?? "paused";
  const mode = snapshot?.settings.trading_mode ?? "paper";
  const control = (path: string, body?: object) => {
    void backendFetch(path, {
      method: "POST",
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    }).catch(() => undefined);
  };
  const resume = () => {
    if (state === "halted" && !window.confirm("Resume after a halt?")) return;
    control("/api/control/resume", state === "halted" ? { confirm: true } : undefined);
  };

  return (
    <header className={`account-bar${compact ? " compact" : ""}`}>
      <strong className="brand">Hexa CDT</strong>
      <span>
        Cash{" "}
        {snapshot?.account.cash == null ? "$--" : money.format(snapshot.account.cash)}
      </span>
      <span>
        Equity{" "}
        {snapshot?.account.equity == null ? "$--" : money.format(snapshot.account.equity)}
      </span>
      <span className="mode-badge">{mode.toUpperCase()}</span>
      <span className={`bot-state ${state}`} title={snapshot?.bot.halt_reason ?? undefined}>
        {state[0].toUpperCase() + state.slice(1)}
      </span>
      {state === "running" ? (
        <button
          type="button"
          disabled={!snapshot}
          onClick={() => control("/api/control/pause")}
        >
          Pause
        </button>
      ) : (
        <button type="button" disabled={!snapshot} onClick={resume}>
          Resume
        </button>
      )}
      <button
        type="button"
        className="kill"
        disabled={!snapshot || state === "halted"}
        onClick={() => control("/api/control/kill")}
      >
        KILL SWITCH
      </button>
    </header>
  );
}

const ICON_PATHS: Record<WorkspaceKey, string[]> = {
  assets: ["M2 5.5 8 2l6 3.5-6 3.5-6-3.5Z", "M2 8.5 8 12l6-3.5", "M2 11.5 8 15l6-3.5"],
  rules: ["M3 4h10", "M3 8h10", "M3 12h6"],
  "rules-raw": ["M6 3 2 8l4 5", "M10 3l4 5-4 5"],
  activity: ["M2 8h3l1.5-4 3 8 1.5-4h3"],
  settings: ["M8 6a2 2 0 1 0 0 4 2 2 0 0 0 0-4Z", "M8 2v2", "M8 12v2", "M2 8h2", "M12 8h2"],
  recommendations: ["M8 2l1.7 4.3L14 8l-4.3 1.7L8 14l-1.7-4.3L2 8l4.3-1.7Z"],
  analysis: ["M2 13V3", "M2 13h12", "M4 10l3-3 2 2 4-5"],
};

function WorkspaceIcon({ workspace }: { workspace: WorkspaceKey }) {
  return (
    <svg
      className="menu-icon"
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.4"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {ICON_PATHS[workspace].map((d) => (
        <path key={d} d={d} />
      ))}
    </svg>
  );
}

type MenuBadges = {
  staleAssets: number;
  errorsToday: number;
  rulesAttention: boolean;
};

function useMenuBadges() {
  const [badges, setBadges] = useState<MenuBadges>({
    staleAssets: getStaleAssets(),
    errorsToday: 0,
    rulesAttention: false,
  });

  useEffect(
    () => subscribeStaleAssets((staleAssets) => setBadges((current) => ({ ...current, staleAssets }))),
    [],
  );

  useEffect(() => {
    let unlisten: (() => void) | undefined;
    void listen<number>(STALE_ASSETS_EVENT, (event) => publishStaleAssets(event.payload)).then(
      (stop) => {
        unlisten = stop;
      },
    );
    return () => unlisten?.();
  }, []);

  useEffect(() => {
    let alive = true;
    const [activityPath, rulesPath] = MENU_BADGE_PATHS;
    const load = async () => {
      const [activity, rules] = await Promise.allSettled([
        // ponytail: the error badge counts the latest 500 events only; page it if a day can exceed that.
        apiJson<{ items: ActivityItem[] }>(activityPath),
        apiJson<{ rules: RuleRecord[] }>(rulesPath),
      ]);
      if (!alive) return;
      setBadges((current) => ({
        ...current,
        errorsToday:
          activity.status === "fulfilled"
            ? countToday(activity.value.items)
            : current.errorsToday,
        rulesAttention:
          rules.status === "fulfilled"
            ? rules.value.rules.some(
                (rule) => rule.status === "waiting" || rule.status === "failed",
              )
            : current.rulesAttention,
      }));
    };
    let timer: number | undefined;
    const tick = async () => {
      await load();
      if (alive) timer = window.setTimeout(tick, 5000);
    };
    void tick();
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, []);

  return badges;
}

function LeftMenu({
  layout,
  actions,
  active,
}: {
  layout: Layout;
  actions: Actions;
  active: WorkspaceKey | null;
}) {
  const collapsed = layout.menu_collapsed;
  const badges = useMenuBadges();
  const [context, setContext] = useState<{ workspace: WorkspaceKey; x: number; y: number } | null>(
    null,
  );
  const location = (key: WorkspaceKey) =>
    Object.entries(layout.windows).find(([, keys]) => keys.includes(key))?.[0];

  useEffect(() => {
    if (!context) return;
    const dismiss = (event: Event) => {
      if ((event.target as HTMLElement | null)?.closest(".workspace-context")) return;
      setContext(null);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setContext(null);
    };
    document.addEventListener("pointerdown", dismiss);
    document.addEventListener("keydown", onKey);
    window.addEventListener("resize", dismiss);
    window.addEventListener("scroll", dismiss, true);
    return () => {
      document.removeEventListener("pointerdown", dismiss);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", dismiss);
      window.removeEventListener("scroll", dismiss, true);
    };
  }, [context]);

  const focus = (key: WorkspaceKey) => {
    actions.focus(key);
    void emit(FOCUS_WORKSPACE_EVENT, key);
  };

  const moveTargets = (key: WorkspaceKey) =>
    location(key) === MAIN ? ["new"] : [MAIN, "new"];

  const entry = (item: (typeof WORKSPACES)[number]) => {
    const where = location(item.key);
    const isActive = where === MAIN && active === item.key;
    const count =
      item.key === "assets"
        ? badges.staleAssets
        : item.key === "activity"
          ? badges.errorsToday
          : 0;
    const attention = item.key === "rules" && badges.rulesAttention;
    const state = where
      ? `${item.title}, open in ${windowName(layout, where)}`
      : `${item.title}, closed`;
    const detail = [
      count > 0 ? `${count} ${item.key === "assets" ? "stale" : "errors today"}` : "",
      attention ? "a rule needs attention" : "",
    ]
      .filter(Boolean)
      .join(", ");
    const label = detail ? `${state}, ${detail}` : state;
    return (
      <button
        key={item.key}
        type="button"
        className={`menu-entry${where ? " open" : ""}${isActive ? " active" : ""}`}
        aria-label={label}
        title={label}
        onClick={() => {
          if (!where) actions.move(item.key, MAIN);
          else focus(item.key);
        }}
        onContextMenu={(event) => {
          event.preventDefault();
          setContext({ workspace: item.key, x: event.clientX, y: event.clientY });
        }}
      >
        <WorkspaceIcon workspace={item.key} />
        {!collapsed && <span className="menu-label">{item.title}</span>}
        <span className="menu-status">
          {count > 0 && (
            <span className={`menu-badge${item.key === "activity" ? " error" : ""}`}>
              {count > 99 ? "99+" : count}
            </span>
          )}
          {attention && <span className="menu-badge-dot" aria-hidden="true" />}
          {where && <span className="open-dot" aria-hidden="true" />}
          {where && isExtra(where) && (
            <span className="window-marker" aria-hidden="true">
              ▣
            </span>
          )}
        </span>
      </button>
    );
  };

  const contextWhere = context ? location(context.workspace) : undefined;
  const contextAlone =
    contextWhere !== undefined &&
    isExtra(contextWhere) &&
    (layout.windows[contextWhere]?.length ?? 0) === 1;

  return (
    <nav className={`left-menu${collapsed ? " collapsed" : ""}`} aria-label="Sub windows">
      <button
        type="button"
        className="collapse-menu"
        aria-label={collapsed ? "Expand menu" : "Collapse menu"}
        onClick={() => actions.setMenuCollapsed(!collapsed)}
      >
        {collapsed ? "»" : "«"}
      </button>
      <div className="menu-group">
        <span className="menu-group-title">Trading</span>
        {TRADING.map(entry)}
      </div>
      <div className="menu-group">
        <span className="menu-group-title">Research</span>
        {RESEARCH.map(entry)}
      </div>
      {context && (
        <div
          className="workspace-context"
          role="menu"
          style={{
            left: Math.max(4, Math.min(context.x, window.innerWidth - 210)),
            top: Math.max(4, Math.min(context.y, window.innerHeight - 260)),
          }}
        >
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setContext(null);
              if (contextWhere) focus(context.workspace);
              else actions.move(context.workspace, MAIN);
            }}
          >
            Open
          </button>
          <button
            type="button"
            role="menuitem"
            disabled={!contextWhere}
            onClick={() => {
              setContext(null);
              actions.close(context.workspace);
            }}
          >
            Close
          </button>
          <button
            type="button"
            role="menuitem"
            disabled={contextAlone}
            onClick={() => {
              setContext(null);
              actions.move(context.workspace, "new");
            }}
          >
            Eject
          </button>
          <span className="workspace-context-label">Move to</span>
          {moveTargets(context.workspace).map((target) => (
            <button
              key={target}
              type="button"
              role="menuitem"
              onClick={() => {
                setContext(null);
                actions.move(context.workspace, target);
              }}
            >
              {target === "new" ? "New window" : windowName(layout, target)}
            </button>
          ))}
        </div>
      )}
    </nav>
  );
}

function StatusBar({
  status,
  actions,
  snapshot,
}: {
  status: string;
  actions: Actions;
  snapshot: BackendSnapshot | null;
}) {
  return (
    <footer className="status-line">
      <span>Data age: --</span>
      <span>
        Requests: {snapshot ? `${snapshot.usage.calls}/${snapshot.usage.cap}` : "--"}
      </span>
      <span>Connection: {status}</span>
      <button type="button" onClick={() => actions.reset()}>
        Reset layout
      </button>
      <button type="button" onClick={() => actions.restart()}>
        Restart app
      </button>
    </footer>
  );
}

function App() {
  const layout = useLayout();
  const dark = useOsDark();
  const status = useBackendStatus();
  const snapshot = useBackendState();
  const label = useMemo(windowLabel, []);
  const [activeWorkspace, setActiveWorkspace] = useState<WorkspaceKey | null>(null);
  const actions = useMemo<Actions>(
    () => ({
      move: (workspace, target) => {
        invoke("move_workspace", { workspace, target }).catch(console.error);
      },
      close: (workspace) => {
        invoke("close_workspace", { workspace }).catch(console.error);
      },
      focus: (workspace) => {
        invoke("focus_workspace", { workspace }).catch(console.error);
      },
      reset: () => {
        for (let index = localStorage.length - 1; index >= 0; index -= 1) {
          const key = localStorage.key(index);
          if (key?.startsWith(DOCK_STATE_PREFIX)) localStorage.removeItem(key);
        }
        invoke("reset_layout").catch(console.error);
      },
      restart: () => {
        invoke("restart_app").catch(console.error);
      },
      ejectCommand: () => {
        invoke("eject_command").catch(console.error);
      },
      restoreCommand: () => {
        invoke("restore_command").catch(console.error);
      },
      focusCommand: () => {
        invoke("focus_command").catch(console.error);
        document.getElementById("command-input")?.focus();
      },
      setCommandWidth: (width) => {
        invoke("set_command_width", { width }).catch(console.error);
      },
      setMenuCollapsed: (collapsed) => {
        invoke("set_menu_collapsed", { collapsed }).catch(console.error);
      },
    }),
    [],
  );

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!event.ctrlKey && !event.metaKey) return;
      if (event.key.toLowerCase() === "k") {
        event.preventDefault();
        actions.focusCommand();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [actions]);

  if (Object.keys(layout.windows).length === 0) {
    return <div className="app-shell loading">Loading…</div>;
  }

  return (
    <ShellContext.Provider value={{ layout, actions, label }}>
      <div className={`app-shell${dark ? " dark" : ""}`}>
        {label === MAIN ? (
          <>
            <AccountBar snapshot={snapshot} />
            <div className="main-body">
              <LeftMenu layout={layout} actions={actions} active={activeWorkspace} />
              <WorkArea label={MAIN} dark={dark} onActiveChange={setActiveWorkspace} />
              <CommandColumn ejected={Boolean(layout.command_window)} />
            </div>
          </>
        ) : label === layout.command_window ? (
          <>
            <AccountBar compact snapshot={snapshot} />
            <CommandPanel own />
          </>
        ) : (
          <>
            <AccountBar compact snapshot={snapshot} />
            <WorkArea label={label} dark={dark} />
          </>
        )}
        <StatusBar status={status} actions={actions} snapshot={snapshot} />
      </div>
    </ShellContext.Provider>
  );
}

export default App;
