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
import { listen } from "@tauri-apps/api/event";
import { getAllWindows, getCurrentWindow } from "@tauri-apps/api/window";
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
  symbol?: string;
  price?: number;
  trade_time_ms?: number;
  sent_ms?: number;
};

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
  const info = await invoke<{ port: number; token: string } | null>("backend_info");
  if (!info) throw new Error("backend not ready");
  return fetch(`http://127.0.0.1:${info.port}${path}`, {
    ...init,
    headers: {
      "X-TDPRT-Token": info.token,
      ...((init?.headers as Record<string, string> | undefined) ?? {}),
    },
  });
}

type ShellContextValue = { layout: Layout; actions: Actions; label: string };

const MAIN = "main";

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
  const candleRef = useRef<{ time: UTCTimestamp; open: number; high: number; low: number; close: number } | null>(null);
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
                if (event.detail) setDetail(event.detail);
                continue;
              }
              if (event.type !== "trade" || typeof event.price !== "number") continue;
              const receivedAt = Date.now();
              const tradeTime = event.trade_time_ms ?? receivedAt;
              const receipt = Math.max(0, receivedAt - tradeTime);
              if (event.symbol) setSymbol(event.symbol);
              const time = Math.floor(tradeTime / 1000) as UTCTimestamp;
              const minute = (Math.floor(time / 60) * 60) as UTCTimestamp;
              const current = candleRef.current;
              const next =
                !current || current.time !== minute
                  ? { time: minute, open: event.price, high: event.price, low: event.price, close: event.price }
                  : {
                      ...current,
                      high: Math.max(current.high, event.price),
                      low: Math.min(current.low, event.price),
                      close: event.price,
                    };
              candleRef.current = next;
              seriesRef.current?.update(next);
              const drawnAt = performance.now();
              requestAnimationFrame(() => {
                if (!alive) return;
                setReceiptMs(receipt);
                setDrawMs(Math.max(0, performance.now() - drawnAt));
                setCount((n) => n + 1);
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

function WorkspaceContent({ workspace }: { workspace: WorkspaceKey }) {
  const { layout, actions, label } = useShell();
  const meta = metaFor(workspace);
  const [error, setError] = useState("");
  const otherWindows = Object.keys(layout.windows).filter(
    (window) => window !== label && window !== layout.command_window,
  );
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
          {otherWindows.length > 0 && (
            <select
              aria-label={`Move ${meta.title} to`}
              value=""
              onChange={(event) => {
                const target = event.target.value;
                if (target) run(() => actions.move(workspace, target));
              }}
            >
              <option value="">Move to</option>
              {otherWindows.map((window) => (
                <option key={window} value={window}>
                  {windowName(layout, window)}
                </option>
              ))}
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
          <button type="button" onClick={() => run(() => actions.close(workspace))}>
            Close
          </button>
        </div>
      </div>
      <p>{meta.body}</p>
      {workspace === "assets" && <DataSpikeChart />}
      {error && <p className="error">{error}</p>}
    </section>
  );
}

function WorkspacePanel(props: IDockviewPanelProps<{ workspace: WorkspaceKey }>) {
  return <WorkspaceContent workspace={props.params.workspace} />;
}

function WorkArea({ label, dark }: { label: string; dark: boolean }) {
  const { layout, actions } = useShell();
  const commandWindow = layout.command_window;
  const [api, setApi] = useState<DockviewApi | null>(null);
  const workspaces = layout.windows[label] ?? [];
  const workspaceKey = workspaces.join(",");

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
    if (!api) return;
    let dragged: WorkspaceKey | null = null;
    const workspaceFrom = (event: Event) => {
      const target = event.target as HTMLElement | null;
      if (!target?.closest(".dv-tab")) return null;
      const panel = api.activeGroup?.activePanel;
      return (panel?.params as { workspace?: WorkspaceKey } | undefined)?.workspace ?? null;
    };
    const start = (event: Event) => {
      dragged = workspaceFrom(event);
    };
    const end = (event: DragEvent | PointerEvent) => {
      if (!dragged) return;
      const workspace = dragged;
      dragged = null;
      const outside =
        event.clientX <= 0 ||
        event.clientY <= 0 ||
        event.clientX >= window.innerWidth ||
        event.clientY >= window.innerHeight;
      if (!outside) return;
      const scale = window.devicePixelRatio || 1;
      const x = event.screenX * scale;
      const y = event.screenY * scale;
      void (async () => {
        try {
          for (const target of await getAllWindows()) {
            if (target.label === label || target.label === commandWindow) continue;
            const [position, size] = await Promise.all([
              target.outerPosition(),
              target.outerSize(),
            ]);
            if (
              x >= position.x &&
              x <= position.x + size.width &&
              y >= position.y &&
              y <= position.y + size.height
            ) {
              actions.move(workspace, target.label);
              return;
            }
          }
          actions.move(workspace, "new");
        } catch {
          actions.move(workspace, "new");
        }
      })();
    };
    const cancel = () => {
      dragged = null;
    };
    document.addEventListener("pointerdown", start);
    document.addEventListener("dragstart", start);
    document.addEventListener("pointerup", end as EventListener);
    document.addEventListener("dragend", end as EventListener);
    window.addEventListener("pointercancel", cancel);
    return () => {
      document.removeEventListener("pointerdown", start);
      document.removeEventListener("dragstart", start);
      document.removeEventListener("pointerup", end as EventListener);
      document.removeEventListener("dragend", end as EventListener);
      window.removeEventListener("pointercancel", cancel);
    };
  }, [api, actions, label, commandWindow]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!event.ctrlKey && !event.metaKey) return;
      if (/^[1-7]$/.test(event.key)) {
        event.preventDefault();
        const workspace = WORKSPACES[Number(event.key) - 1].key;
        const open = Object.entries(layout.windows).find(([, keys]) =>
          keys.includes(workspace),
        )?.[0];
        if (open) actions.focus(workspace);
        else actions.move(workspace, label);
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
      <label className="command-label" htmlFor="command-input">
        Type a command...
      </label>
      <textarea
        id="command-input"
        rows={own ? 8 : 4}
        placeholder="Type a command..."
      />
      <div className="command-confirm">
        The confirmation appears here once a command is understood.
      </div>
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
      <strong className="brand">TDPRT</strong>
      <span>
        Cash{" "}
        {snapshot?.account.cash == null ? "$--" : money.format(snapshot.account.cash)}
      </span>
      <span>
        Equity{" "}
        {snapshot?.account.equity == null ? "$--" : money.format(snapshot.account.equity)}
      </span>
      <span className="mode-badge">{mode.toUpperCase()}</span>
      <span className="bot-state" title={snapshot?.bot.halt_reason ?? undefined}>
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

function LeftMenu({ layout, actions }: { layout: Layout; actions: Actions }) {
  const collapsed = layout.menu_collapsed;
  const location = (key: WorkspaceKey) =>
    Object.entries(layout.windows).find(([, keys]) => keys.includes(key))?.[0];
  const entry = (item: (typeof WORKSPACES)[number]) => {
    const where = location(item.key);
    return (
      <button
        key={item.key}
        type="button"
        className="menu-entry"
        aria-pressed={Boolean(where)}
        title={where ? `${item.title}: open in ${windowName(layout, where)}` : `${item.title}: closed`}
        onClick={() => (where ? actions.focus(item.key) : actions.move(item.key, MAIN))}
      >
        <span aria-hidden="true">{where ? "●" : "○"}</span>
        {!collapsed && <span>{item.title}</span>}
        {where && isExtra(where) && (
          <span className="window-marker" aria-label="in another window">
            ▣
          </span>
        )}
      </button>
    );
  };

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
    </footer>
  );
}

function App() {
  const layout = useLayout();
  const dark = useOsDark();
  const status = useBackendStatus();
  const snapshot = useBackendState();
  const label = useMemo(windowLabel, []);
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
        invoke("reset_layout").catch(console.error);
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
              <LeftMenu layout={layout} actions={actions} />
              <WorkArea label={MAIN} dark={dark} />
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
