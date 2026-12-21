# Navigation

Hexa CDT (Compiled Declarative Trading) sub-window navigation (UI/menu change on `ui-menu-nav`).

## Model

- Workspaces are fixed: `assets`, `rules`, `rules-raw`, `activity`, `settings`, `recommendations`, `analysis` (`ui/src/App.tsx`, `WORKSPACES`).
- One copy of each workspace exists at most once. Layout state is `{windows, command_window, command_width, menu_collapsed}` (`ui/src/App.tsx`, `ui/src-tauri/src/lib.rs`).
- The main window may hold several workspaces. Every extra window holds exactly one workspace; loading a layout with more moves the rest back to main.
- The Tauri backend owns window/layout state and persists it to `%APPDATA%\com.tdprt.desktop\layout.txt`. Frontend reads it with `get_layout` and listens for `layout-changed` (`ui/src/App.tsx:useLayout`, `ui/src-tauri/src/lib.rs:save_layout/emit_layout`).
- Dockview panel arrangement is stored per window in `localStorage` key `tdprt-dockview:<window-label>` (`ui/src/App.tsx:WorkArea`). `Reset layout` clears those keys and calls `reset_layout`.
- The Command box is not a workspace; it is pinned in main or ejected to its own window (`command_window`).

## Left menu (main window only)

`LeftMenu` (`ui/src/App.tsx`) renders Trading/Research groups with icon + label, collapse toggle, open dot, extra-window marker (`▣`), and badges.

- Click closed entry: `actions.move(workspace, "main")` (opens in main).
- Click open entry: `actions.focus(workspace)` and emit `tdprt:focus-workspace` so the window comes forward and Dockview activates that panel. Clicking never closes; use the tab close button, context menu `Close`, or `Ctrl+W`.
- Right-click: context menu with `Open`, `Close`, `Eject` (`move` to `new`), `Move to` (`Main window` and `New window` only). `Close` disabled when closed; `Eject` disabled when alone in an extra window.
- Collapse hides labels/group titles and keeps icons/tooltips/badges; state is saved via `set_menu_collapsed`.
- Badges poll every 5s: today's error Activity count (`/api/activity?kind=error&limit=500`, local-day filter in UI) and Rules attention when any rule is `waiting`/`failed` (`/api/rules`). The stale Assets badge reuses the Assets panel's rows poll (sent to all windows as `tdprt:stale-assets`) and never calls `/api/assets/rows` itself.

## Work area / panel activation

`WorkArea` (`ui/src/App.tsx`) hosts `DockviewReact` and hides the Dockview tab strip with CSS (`ui/src/App.css`, `.dv-tabs-and-actions-container { display:none }`).

- On layout changes it adds/removes Dockview panels to match `layout.windows[label]`.
- It reports the active Dockview panel up to `App` so the menu can highlight the active main-window workspace.
- It listens for `tdprt:focus-workspace` and calls `api.getPanel(id)?.api.setActive()`. This is needed because Rust `focus_workspace` only focuses the OS window.

## Header actions

Each workspace header (`WorkspaceContent`) has `Move to` (`Main window` and `New window` only, shown in extra windows) and `Eject` (`move` to `new`, disabled when the workspace is alone in an extra window). Close is intentionally not in the header; closing is via menu or `Ctrl+W`.

## Keyboard

Handled in `WorkArea` (`ui/src/App.tsx`):

- `Ctrl+1..Ctrl+7`: workspace in menu order. If open, focus its window and emit panel activation; if closed, open it in the current window.
- `Ctrl+W`: close the active Dockview panel workspace.
- `Ctrl+K` (global in `App`): focus Command box.

## Backend commands (Tauri)

`ui/src-tauri/src/lib.rs`:

- `move_workspace(workspace, target)`: removes workspace from its current window, adds to `target` (`main` or `new`), creates/focuses windows as needed, saves layout, emits `layout-changed`. An extra window rejects a second workspace.
- `close_workspace(workspace)`: removes workspace; drops empty extra windows; saves/emits.
- `focus_workspace(workspace)`: finds the window containing the workspace and focuses/unminimizes it (no Dockview panel activation).
- `set_menu_collapsed`, `reset_layout`, `eject_command`/`restore_command`/`focus_command`, `set_command_width`: mutate/persist layout and emit updates.

## Notes

- Extra windows have no left menu and hold one workspace; use header Move to/Eject or the main menu.
- Dragging Dockview tabs out is not a navigation path (tab strip is hidden).
- `// ponytail:` in `App.tsx`: error badge counts only the latest 500 error events.
