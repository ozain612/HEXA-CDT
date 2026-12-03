# Current Stage

Milestone 0a: Windows/Tauri shell spike.

## Done

- Repo bootstrap, docs, Windows CI.
- Stdlib `backend/spike_server.py` with token, Host and Origin checks; 3 pytest tests pass.
- React + Dockview UI with `Command`, `Rules` and `Activity` workspaces as side-by-side floating MDI windows.
- OS light/dark theme follows the system; shell uses the system UI font stack.
- Dockview theme is applied through the `theme` prop, so Windows light mode no longer falls back to the dark Abyss theme.
- Bundled PyInstaller sidecar and backend status polling.
- Tray icon/menu, close-to-hide main window, and native popout window.
- Drag-to-popout: dragging a floating workspace titlebar outside the window opens the native window.
- The explicit `Pop out as native window` button still works.
- Sidecar spawn uses a Windows process group so `kill_backend` can stop the PyInstaller wrapper and its child.

## Verified

- `python -m pytest -q`: 3 passed.
- `cargo fmt`, `npm run build`, `npm run tauri build --debug --no-bundle`.
- GUI: dragging `Command` out by its floating titlebar opens a native window that renders the workspace; closing it leaves the main window running.
- OS light and dark both verified by screenshot pixel analysis: dark shell was 96.3% dark pixels, light shell 96.1% light pixels.

## Remaining

- Graceful tray `Quit` not verified via automation; the overflow tray icon is visible to UIAutomation, but the native menu did not open under automated clicks. The handler is code-reviewed only.
- No automated GUI regression test.

## Next

Verify tray `Quit` manually, then start milestone 0b.

