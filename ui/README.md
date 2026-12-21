# Hexa CDT UI

React + TypeScript front end for Hexa CDT, hosted in the Tauri desktop shell.

## Commands

- `npm run dev` - Vite dev server for browser-only UI work.
- `npm run build` - typecheck and build the frontend.
- `npm run sidecar:build` - build the Python backend into a PyInstaller sidecar.
- `npm run tauri -- dev` - run the desktop shell in development.
- `npm run tauri -- build --debug --no-bundle` - build a debug executable.

## Shell behavior

The main window uses an SSMS-style layout: an account bar, an always-visible left menu, a Dockview work area, a pinned Command box on the right, and a status line. `Rules` and `Activity` open by default. The left menu lists Assets, Rules, Rules (Raw), Activity, Settings, Recommendations and Asset analysis.

Each sub window has **Move to**, **Eject** and **Close**. Eject, Move to, or dragging a tab outside its window moves that sub window into another real window; closing an extra window returns its sub windows to the main window. A sub window exists in one place only. The Command box is not a tab or menu entry; it can be ejected to its own window and brought back. Tabs, command width and menu state are saved, restored at startup, and can be reset from the status line.

Keyboard: `Ctrl+1` to `Ctrl+7` opens or focuses the menu entries, `Ctrl+K` focuses the Command box, and `Ctrl+W` closes the active sub window. Closing the main window hides it to the tray; **Open** in the tray restores the main and extra windows.

The shell follows the OS light/dark preference and uses the system UI font stack. `npm run lint` runs `tsc --noEmit`.
