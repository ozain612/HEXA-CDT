# TDPRT UI

React + TypeScript front end for TDPRT, hosted in the Tauri desktop shell.

## Commands

- `npm run dev` - Vite dev server for browser-only UI work.
- `npm run build` - typecheck and build the frontend.
- `npm run sidecar:build` - build the Python backend into a PyInstaller sidecar.
- `npm run tauri -- dev` - run the desktop shell in development.
- `npm run tauri -- build --debug --no-bundle` - build a debug executable.

## Shell behavior

`Command`, `Rules` and `Activity` are floating workspace windows inside the main window. Drag a workspace titlebar outside the main window, or use **Pop out as native window**, to open that workspace in a real native window. The native window is a second view of the same backend state; the floating window stays in place.

The shell follows the OS light/dark preference and uses the system UI font stack.
