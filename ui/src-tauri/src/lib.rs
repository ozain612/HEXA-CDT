use serde::Serialize;
use std::sync::Mutex;
use tauri::{
    Emitter, Manager, RunEvent, WebviewUrl, WebviewWindowBuilder, WindowEvent,
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
};
use tauri_plugin_shell::{
    ShellExt,
    process::{CommandChild, CommandEvent},
};
use uuid::Uuid;

#[derive(Clone, Serialize)]
struct BackendInfo {
    port: u16,
    token: String,
}

#[derive(Default)]
struct AppState {
    info: Mutex<Option<BackendInfo>>,
    child: Mutex<Option<CommandChild>>,
}

#[tauri::command]
fn backend_info(state: tauri::State<'_, AppState>) -> Option<BackendInfo> {
    state.info.lock().unwrap().clone()
}

#[tauri::command]
async fn open_workspace_window(
    app: tauri::AppHandle,
    workspace: String,
    title: String,
) -> Result<(), String> {
    let safe = workspace
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_')
        .collect::<String>();
    if safe.is_empty() {
        return Err("invalid workspace".into());
    }

    let label = format!("workspace-{safe}");
    if let Some(window) = app.get_webview_window(&label) {
        let _ = window.set_focus();
        return Ok(());
    }

    WebviewWindowBuilder::new(&app, label, WebviewUrl::App("index.html".into()))
        .title(title)
        .inner_size(900.0, 700.0)
        .build()
        .map(|_| ())
        .map_err(|error| error.to_string())
}

fn kill_backend(app: &tauri::AppHandle) {
    if let Some(state) = app.try_state::<AppState>() {
        if let Some(child) = state.child.lock().unwrap().take() {
            let _ = child.kill();
        }
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .manage(AppState::default())
        .invoke_handler(tauri::generate_handler![
            backend_info,
            open_workspace_window
        ])
        .setup(|app| {
            let token = Uuid::new_v4().to_string();
            let sidecar_command = app
                .shell()
                .sidecar("backend-spike")
                .expect("backend sidecar is not configured")
                .args(["--token", token.as_str()])
                .set_process_group(true);
            let (mut receiver, child) = sidecar_command
                .spawn()
                .expect("failed to start backend sidecar");
            *app.state::<AppState>().child.lock().unwrap() = Some(child);

            let app_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                while let Some(event) = receiver.recv().await {
                    match event {
                        CommandEvent::Stdout(bytes) => {
                            let line = String::from_utf8_lossy(&bytes);
                            let Some(port) = line
                                .trim()
                                .strip_prefix("PORT=")
                                .and_then(|value| value.parse::<u16>().ok())
                            else {
                                continue;
                            };
                            let info = BackendInfo {
                                port,
                                token: token.clone(),
                            };
                            if let Some(state) = app_handle.try_state::<AppState>() {
                                *state.info.lock().unwrap() = Some(info.clone());
                            }
                            let _ = app_handle.emit("backend-ready", info);
                        }
                        CommandEvent::Terminated(_) => {
                            if let Some(state) = app_handle.try_state::<AppState>() {
                                *state.info.lock().unwrap() = None;
                            }
                            let _ = app_handle.emit("backend-stopped", ());
                        }
                        _ => {}
                    }
                }
            });

            let open = MenuItem::with_id(app, "open", "Open", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open, &quit])?;

            TrayIconBuilder::new()
                .icon(app.default_window_icon().unwrap().clone())
                .tooltip("TDPRT")
                .menu(&menu)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "open" => {
                        if let Some(window) = app.get_webview_window("main") {
                            let _ = window.show();
                            let _ = window.set_focus();
                        }
                    }
                    "quit" => {
                        kill_backend(app);
                        app.exit(0);
                    }
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        let app = tray.app_handle();
                        if let Some(window) = app.get_webview_window("main") {
                            let _ = window.show();
                            let _ = window.set_focus();
                        }
                    }
                })
                .build(app)?;

            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                if window.label() == "main" {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run(|app_handle, event| {
            if let RunEvent::Exit = event {
                kill_backend(app_handle);
            }
        });
}
