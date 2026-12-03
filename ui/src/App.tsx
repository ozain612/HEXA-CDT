import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { getCurrentWindow } from "@tauri-apps/api/window";
import {
  DockviewReact,
  themeDark,
  themeLight,
  type DockviewApi,
  type DockviewReadyEvent,
  type IDockviewPanelProps,
} from "dockview-react";
import "dockview-react/dist/styles/dockview.css";
import "./App.css";

type BackendInfo = {
  port: number;
  token: string;
};

type WorkspaceKey = "command" | "rules" | "activity";

const WORKSPACES: Record<WorkspaceKey, { title: string; body: string }> = {
  command: {
    title: "Command",
    body: "Type a plain-English rule here. The parser and confirmation flow arrive in a later milestone.",
  },
  rules: {
    title: "Rules",
    body: "Saved rules will appear here, one plain sentence per line.",
  },
  activity: {
    title: "Activity",
    body: "The bot's orders, waiting reasons and safety events will appear here.",
  },
};

function metaFor(workspace: string) {
  return WORKSPACES[workspace as WorkspaceKey] ?? {
    title: workspace,
    body: "Unknown workspace.",
  };
}

function useBackendStatus() {
  const [info, setInfo] = useState<BackendInfo | null>(null);
  const [status, setStatus] = useState("starting");

  useEffect(() => {
    let alive = true;
    let timer: number | undefined;

    const tick = async () => {
      if (!alive) return;
      try {
        const next = await invoke<BackendInfo | null>("backend_info");
        if (!alive) return;
        if (!next) {
          setStatus("starting");
        } else {
          setInfo(next);
          const response = await fetch(
            `http://127.0.0.1:${next.port}/health`,
            { headers: { "X-TDPRT-Token": next.token } },
          );
          if (alive) {
            setStatus(response.ok ? "connected" : `error ${response.status}`);
          }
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

  return { info, status };
}

function BackendStatus() {
  const { info, status } = useBackendStatus();
  return (
    <span className={`backend-status backend-${status.replace(/ /g, "-")}`}>
      Backend: {status}
      {info ? ` - 127.0.0.1:${info.port}` : ""}
    </span>
  );
}

function WorkspaceContent({
  workspace,
  canPopOut = false,
}: {
  workspace: string;
  canPopOut?: boolean;
}) {
  const meta = metaFor(workspace);
  const [error, setError] = useState("");

  async function popOut() {
    try {
      await invoke("open_workspace_window", {
        workspace,
        title: meta.title,
      });
    } catch (value) {
      setError(String(value));
    }
  }

  return (
    <section className="workspace">
      <div className="workspace-header">
        <h2>{meta.title}</h2>
        {canPopOut && (
          <button type="button" onClick={popOut}>
            Pop out as native window
          </button>
        )}
      </div>
      <p>{meta.body}</p>
      {error && <p className="error">{error}</p>}
      <p className="muted">
        Milestone 0a spike: floating workspace windows, drag one outside this
        window to open it natively, bundled Python sidecar and token-protected
        local API.
      </p>
    </section>
  );
}

function WorkspacePanel(
  props: IDockviewPanelProps<{ workspace: WorkspaceKey }>,
) {
  return <WorkspaceContent workspace={props.params.workspace} canPopOut />;
}

function poppedWorkspace() {
  const fromUrl = new URLSearchParams(window.location.search).get("workspace");
  if (fromUrl) return fromUrl;
  try {
    const label = getCurrentWindow().label;
    return label.startsWith("workspace-") ? label.slice("workspace-".length) : null;
  } catch {
    return null;
  }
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

function App() {
  const [api, setApi] = useState<DockviewApi | null>(null);
  const dark = useOsDark();
  const popped = poppedWorkspace();

  useEffect(() => {
    if (!api) return;

    let dragged: WorkspaceKey | null = null;
    let dragKind: "html5" | "pointer" | null = null;
    let droppedInside = false;
    let leaveTimer: number | undefined;

    const workspaceOf = (panel: { params?: unknown } | undefined) =>
      (panel?.params as { workspace?: WorkspaceKey } | undefined)?.workspace ??
      null;
    const clearLeaveTimer = () => {
      if (leaveTimer === undefined) return;
      window.clearTimeout(leaveTimer);
      leaveTimer = undefined;
    };
    const popOut = (workspace: WorkspaceKey) => {
      invoke("open_workspace_window", {
        workspace,
        title: WORKSPACES[workspace].title,
      }).catch((error) => console.error("popout failed", error));
    };
    const startDrag = (
      workspace: WorkspaceKey | null,
      nativeEvent: DragEvent | PointerEvent,
    ) => {
      dragged = workspace;
      dragKind = nativeEvent instanceof PointerEvent ? "pointer" : "html5";
      droppedInside = false;
      clearLeaveTimer();
    };
    const panelStart = api.onWillDragPanel((event) => {
      startDrag(workspaceOf(event.panel), event.nativeEvent);
    });
    const groupStart = api.onWillDragGroup((event) => {
      startDrag(workspaceOf(event.group.activePanel), event.nativeEvent);
    });
    const dropped = api.onDidDrop(() => {
      droppedInside = true;
    });
    const floatingTitleBarDown = (event: PointerEvent) => {
      const target = event.target as HTMLElement | null;
      if (!target?.closest(".dv-floating-titlebar")) return;
      const workspace = workspaceOf(api.activeGroup?.activePanel);
      if (workspace) startDrag(workspace, event);
    };

    const endDrag = (
      event: DragEvent | PointerEvent,
      kind: "html5" | "pointer",
    ) => {
      if (!dragged || dragKind !== kind) return;
      const workspace = dragged;
      dragged = null;
      dragKind = null;
      clearLeaveTimer();
      if (kind === "html5" && droppedInside) return;

      const outside =
        event.clientX <= 0 ||
        event.clientY <= 0 ||
        event.clientX >= window.innerWidth ||
        event.clientY >= window.innerHeight;
      if (!outside) return;

      popOut(workspace);
    };
    const dragEnd = (event: DragEvent) => endDrag(event, "html5");
    const pointerEnd = (event: PointerEvent) => endDrag(event, "pointer");
    const pointerCancel = () => {
      dragged = null;
      dragKind = null;
      clearLeaveTimer();
    };
    const pointerLeave = () => {
      if (!dragged || dragKind !== "pointer") return;
      clearLeaveTimer();
      leaveTimer = window.setTimeout(() => {
        leaveTimer = undefined;
        const workspace = dragged;
        dragged = null;
        dragKind = null;
        if (workspace) popOut(workspace);
      }, 150);
    };
    const pointerEnter = () => clearLeaveTimer();

    document.addEventListener("dragend", dragEnd);
    document.addEventListener("pointerdown", floatingTitleBarDown);
    document.documentElement.addEventListener("pointerleave", pointerLeave);
    document.documentElement.addEventListener("pointerenter", pointerEnter);
    window.addEventListener("pointerup", pointerEnd);
    window.addEventListener("pointercancel", pointerCancel);
    return () => {
      panelStart.dispose();
      groupStart.dispose();
      dropped.dispose();
      clearLeaveTimer();
      document.removeEventListener("dragend", dragEnd);
      document.removeEventListener("pointerdown", floatingTitleBarDown);
      document.documentElement.removeEventListener("pointerleave", pointerLeave);
      document.documentElement.removeEventListener("pointerenter", pointerEnter);
      window.removeEventListener("pointerup", pointerEnd);
      window.removeEventListener("pointercancel", pointerCancel);
    };
  }, [api]);

  if (popped) {
    return (
      <main className="popped-shell">
        <WorkspaceContent workspace={popped} />
      </main>
    );
  }

  const onReady = (event: DockviewReadyEvent) => {
    const width = event.api.width || 1200;
    const height = event.api.height || 800;
    const workspaces = Object.keys(WORKSPACES) as WorkspaceKey[];
    const gap = 16;
    const windowWidth = Math.max(
      240,
      (width - gap * (workspaces.length + 1)) / workspaces.length,
    );
    const windowHeight = Math.max(220, height - gap * 2);

    workspaces.forEach((workspace, index) => {
      if (event.api.getPanel(workspace)) return;
      event.api.addPanel({
        id: workspace,
        component: "workspace",
        title: WORKSPACES[workspace].title,
        params: { workspace },
        floating: {
          x: gap + index * (windowWidth + gap),
          y: gap,
          width: windowWidth,
          height: windowHeight,
        },
      });
    });
    setApi(event.api);
  };

  return (
    <div className="app-shell">
      <header className="status-bar">
        <strong>TDPRT</strong>
        <span className="muted">Milestone 0a shell spike</span>
        <BackendStatus />
      </header>
      <div className="dockview-host">
        <DockviewReact
          theme={dark ? themeDark : themeLight}
          components={{ workspace: WorkspacePanel }}
          floatingGroupDragHandle="titlebar"
          floatingGroupBounds="boundedWithinViewport"
          onReady={onReady}
        />
      </div>
    </div>
  );
}

export default App;


