use serde::Serialize;
use std::{
    collections::{BTreeMap, HashSet},
    fs,
    path::PathBuf,
    sync::Mutex,
};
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

const WORKSPACES: [(&str, &str); 7] = [
    ("assets", "Assets"),
    ("rules", "Rules"),
    ("rules-raw", "Rules (Raw)"),
    ("activity", "Activity"),
    ("settings", "Settings"),
    ("recommendations", "Recommendations"),
    ("analysis", "Asset analysis"),
];
const MAIN: &str = "main";
const COMMAND: &str = "Command";
const DEFAULT_COMMAND_WIDTH: u16 = 340;

#[derive(Clone, Serialize)]
struct BackendInfo {
    port: u16,
    token: String,
}

#[derive(Clone, Serialize)]
struct Layout {
    windows: BTreeMap<String, Vec<String>>,
    command_window: Option<String>,
    command_width: u16,
    menu_collapsed: bool,
}

impl Default for Layout {
    fn default() -> Self {
        Self {
            windows: BTreeMap::new(),
            command_window: None,
            command_width: DEFAULT_COMMAND_WIDTH,
            menu_collapsed: false,
        }
    }
}

#[derive(Default)]
struct AppState {
    info: Mutex<Option<BackendInfo>>,
    child: Mutex<Option<CommandChild>>,
    layout: Mutex<Layout>,
    next_extra: Mutex<u32>,
}

fn is_workspace(key: &str) -> bool {
    WORKSPACES.iter().any(|(id, _)| *id == key)
}

fn title_for(key: &str) -> String {
    WORKSPACES
        .iter()
        .find(|(id, _)| *id == key)
        .map(|(_, title)| (*title).to_string())
        .unwrap_or_else(|| key.to_string())
}

fn window_title(keys: &[String]) -> String {
    match keys {
        [] => "TDPRT".into(),
        [only] => title_for(only),
        many => format!("{} + {}", title_for(&many[0]), many.len() - 1),
    }
}

fn default_layout() -> Layout {
    let mut layout = Layout::default();
    layout
        .windows
        .insert(MAIN.to_string(), vec!["rules".into(), "activity".into()]);
    layout
}

fn normalize_layout(mut layout: Layout) -> Layout {
    let mut labels = vec![MAIN.to_string()];
    labels.extend(
        layout
            .windows
            .keys()
            .filter(|label| label.as_str() != MAIN)
            .cloned(),
    );
    layout.windows.entry(MAIN.to_string()).or_default();
    let mut seen = HashSet::new();
    for label in labels {
        if let Some(keys) = layout.windows.get_mut(&label) {
            keys.retain(|key| is_workspace(key) && seen.insert(key.clone()));
        }
    }
    let empties: Vec<String> = layout
        .windows
        .iter()
        .filter(|(label, keys)| label.as_str() != MAIN && keys.is_empty())
        .map(|(label, _)| label.clone())
        .collect();
    for label in empties {
        layout.windows.remove(&label);
    }
    if let Some(label) = &layout.command_window {
        if !label.starts_with("extra-") || layout.windows.contains_key(label) {
            layout.command_window = None;
        }
    }
    layout.command_width = layout.command_width.clamp(240, 640);
    layout
}

fn layout_path(app: &tauri::AppHandle) -> PathBuf {
    app.path()
        .app_data_dir()
        .map(|dir| dir.join("layout.txt"))
        .unwrap_or_else(|_| PathBuf::from("layout.txt"))
}

fn load_layout(app: &tauri::AppHandle) -> Layout {
    let Ok(text) = fs::read_to_string(layout_path(app)) else {
        return default_layout();
    };
    let mut layout = Layout::default();
    let mut found = false;
    for line in text.lines() {
        let Some((label, value)) = line.split_once('=') else {
            continue;
        };
        found = true;
        match label {
            "command" => {
                layout.command_window = Some(value.to_string());
            }
            "command_width" => {
                if let Ok(width) = value.parse::<u16>() {
                    layout.command_width = width;
                }
            }
            "menu_collapsed" => {
                layout.menu_collapsed = value == "1";
            }
            _ if label == MAIN || label.starts_with("extra-") => {
                let list = value
                    .split(',')
                    .filter(|key| !key.is_empty() && is_workspace(key))
                    .map(str::to_string)
                    .collect();
                layout.windows.insert(label.to_string(), list);
            }
            _ => {}
        }
    }
    if !found {
        return default_layout();
    }
    let layout = normalize_layout(layout);
    if layout.command_window.is_none() && layout.windows.values().all(Vec::is_empty) {
        default_layout()
    } else {
        layout
    }
}

fn save_layout(app: &tauri::AppHandle, layout: &Layout) {
    let path = layout_path(app);
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    let mut lines: Vec<String> = layout
        .windows
        .iter()
        .map(|(label, keys)| format!("{}={}", label, keys.join(",")))
        .collect();
    if let Some(label) = &layout.command_window {
        lines.push(format!("command={label}"));
    }
    lines.push(format!("command_width={}", layout.command_width));
    lines.push(format!(
        "menu_collapsed={}",
        u8::from(layout.menu_collapsed)
    ));
    let _ = fs::write(path, lines.join("\n"));
}

fn publish_layout(app: &tauri::AppHandle) {
    let layout = app.state::<AppState>().layout.lock().unwrap().clone();
    save_layout(app, &layout);
    for (label, keys) in &layout.windows {
        if label != MAIN {
            if let Some(window) = app.get_webview_window(label) {
                let _ = window.set_title(&window_title(keys));
            }
        }
    }
    if let Some(label) = &layout.command_window {
        if let Some(window) = app.get_webview_window(label) {
            let _ = window.set_title(COMMAND);
        }
    }
    let _ = app.emit("layout-changed", layout);
}

fn create_extra_window(app: &tauri::AppHandle, label: &str, title: String) -> Result<(), String> {
    if app.get_webview_window(label).is_some() {
        return Ok(());
    }
    WebviewWindowBuilder::new(app, label.to_string(), WebviewUrl::App("index.html".into()))
        .title(title)
        .inner_size(900.0, 700.0)
        .build()
        .map(|_| ())
        .map_err(|error| error.to_string())
}

fn ensure_windows(app: &tauri::AppHandle) {
    let layout = app.state::<AppState>().layout.lock().unwrap().clone();
    for (label, keys) in &layout.windows {
        if label != MAIN {
            let _ = create_extra_window(app, label, window_title(keys));
        }
    }
    if let Some(label) = &layout.command_window {
        let _ = create_extra_window(app, label, COMMAND.to_string());
    }
    for (label, window) in app.webview_windows() {
        let keep = layout.windows.contains_key(&label)
            || layout.command_window.as_deref() == Some(label.as_str());
        if label.starts_with("extra-") && !keep {
            let _ = window.close();
        }
    }
}

fn remove_from_layout(layout: &mut Layout, workspace: &str) {
    for keys in layout.windows.values_mut() {
        if let Some(index) = keys.iter().position(|key| key == workspace) {
            keys.remove(index);
            return;
        }
    }
}

fn empty_extras(layout: &Layout) -> Vec<String> {
    layout
        .windows
        .iter()
        .filter(|(label, keys)| label.as_str() != MAIN && keys.is_empty())
        .map(|(label, _)| label.clone())
        .collect()
}

fn remove_empty_extras(layout: &mut Layout) {
    let empties = empty_extras(layout);
    for label in empties {
        layout.windows.remove(&label);
    }
}

fn move_in_layout(layout: &mut Layout, workspace: &str, target: &str) {
    remove_from_layout(layout, workspace);
    let keys = layout.windows.entry(target.to_string()).or_default();
    if !keys.iter().any(|key| key == workspace) {
        keys.push(workspace.to_string());
    }
    remove_empty_extras(layout);
}

fn close_in_layout(layout: &mut Layout, workspace: &str) {
    remove_from_layout(layout, workspace);
    remove_empty_extras(layout);
}

fn next_extra_label(app: &tauri::AppHandle) -> String {
    let state = app.state::<AppState>();
    let mut next = state.next_extra.lock().unwrap();
    let label = format!("extra-{}", *next);
    *next += 1;
    label
}

fn show_all_windows(app: &tauri::AppHandle) {
    for window in app.webview_windows().values() {
        let _ = window.show();
    }
    if let Some(main) = app.get_webview_window(MAIN) {
        let _ = main.set_focus();
    }
}

fn kill_backend(app: &tauri::AppHandle) {
    if let Some(state) = app.try_state::<AppState>() {
        if let Some(child) = state.child.lock().unwrap().take() {
            let _ = child.kill();
        }
    }
}

#[tauri::command]
fn backend_info(state: tauri::State<'_, AppState>) -> Option<BackendInfo> {
    state.info.lock().unwrap().clone()
}

#[tauri::command]
fn layout_state(state: tauri::State<'_, AppState>) -> Layout {
    state.layout.lock().unwrap().clone()
}

#[tauri::command]
async fn move_workspace(
    app: tauri::AppHandle,
    workspace: String,
    target: String,
) -> Result<(), String> {
    if !is_workspace(&workspace) {
        return Err("invalid workspace".into());
    }
    let target = if target == "new" {
        next_extra_label(&app)
    } else {
        target
    };
    if target != MAIN && !target.starts_with("extra-") {
        return Err("invalid window".into());
    }
    if app
        .state::<AppState>()
        .layout
        .lock()
        .unwrap()
        .command_window
        .as_deref()
        == Some(&target)
    {
        return Err("invalid window".into());
    }

    {
        let state = app.state::<AppState>();
        let mut layout = state.layout.lock().unwrap();
        move_in_layout(&mut layout, &workspace, &target);
    }

    ensure_windows(&app);
    publish_layout(&app);
    if let Some(window) = app.get_webview_window(&target) {
        let _ = window.show();
        let _ = window.set_focus();
    }
    Ok(())
}

#[tauri::command]
fn close_workspace(app: tauri::AppHandle, workspace: String) -> Result<(), String> {
    if !is_workspace(&workspace) {
        return Err("invalid workspace".into());
    }
    {
        let state = app.state::<AppState>();
        let mut layout = state.layout.lock().unwrap();
        close_in_layout(&mut layout, &workspace);
    }
    ensure_windows(&app);
    publish_layout(&app);
    Ok(())
}

#[tauri::command]
fn focus_workspace(app: tauri::AppHandle, workspace: String) -> Result<(), String> {
    let layout = app.state::<AppState>().layout.lock().unwrap().clone();
    for (label, keys) in &layout.windows {
        if keys.contains(&workspace) {
            if let Some(window) = app.get_webview_window(label) {
                let _ = window.show();
                let _ = window.set_focus();
                return Ok(());
            }
        }
    }
    Err("workspace is not open".into())
}

#[tauri::command]
async fn eject_command(app: tauri::AppHandle) -> Result<(), String> {
    let existing = app
        .state::<AppState>()
        .layout
        .lock()
        .unwrap()
        .command_window
        .clone();
    if let Some(label) = existing {
        if let Some(window) = app.get_webview_window(&label) {
            let _ = window.show();
            let _ = window.set_focus();
        }
        return Ok(());
    }
    let label = next_extra_label(&app);
    app.state::<AppState>()
        .layout
        .lock()
        .unwrap()
        .command_window = Some(label.clone());
    ensure_windows(&app);
    publish_layout(&app);
    if let Some(window) = app.get_webview_window(&label) {
        let _ = window.show();
        let _ = window.set_focus();
    }
    Ok(())
}

#[tauri::command]
fn restore_command(app: tauri::AppHandle) -> Result<(), String> {
    let label = app
        .state::<AppState>()
        .layout
        .lock()
        .unwrap()
        .command_window
        .take();
    if let Some(label) = label {
        if let Some(window) = app.get_webview_window(&label) {
            let _ = window.close();
        }
    }
    ensure_windows(&app);
    publish_layout(&app);
    if let Some(main) = app.get_webview_window(MAIN) {
        let _ = main.show();
        let _ = main.set_focus();
    }
    Ok(())
}

#[tauri::command]
fn focus_command(app: tauri::AppHandle) -> Result<(), String> {
    let label = app
        .state::<AppState>()
        .layout
        .lock()
        .unwrap()
        .command_window
        .clone();
    let target = label
        .as_deref()
        .and_then(|label| app.get_webview_window(label))
        .or_else(|| app.get_webview_window(MAIN))
        .ok_or("no window")?;
    let _ = target.show();
    let _ = target.set_focus();
    Ok(())
}

#[tauri::command]
fn set_command_width(app: tauri::AppHandle, width: u16) -> Result<(), String> {
    app.state::<AppState>().layout.lock().unwrap().command_width = width.clamp(240, 640);
    publish_layout(&app);
    Ok(())
}

#[tauri::command]
fn set_menu_collapsed(app: tauri::AppHandle, collapsed: bool) -> Result<(), String> {
    app.state::<AppState>()
        .layout
        .lock()
        .unwrap()
        .menu_collapsed = collapsed;
    publish_layout(&app);
    Ok(())
}

#[tauri::command]
fn reset_layout(app: tauri::AppHandle) -> Result<(), String> {
    {
        let state = app.state::<AppState>();
        *state.layout.lock().unwrap() = default_layout();
        *state.next_extra.lock().unwrap() = 1;
    }
    for (label, window) in app.webview_windows() {
        if label.starts_with("extra-") {
            let _ = window.close();
        }
    }
    ensure_windows(&app);
    publish_layout(&app);
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(window) = app.get_webview_window(MAIN) {
                let _ = window.show();
                let _ = window.set_focus();
            }
        }))
        .plugin(tauri_plugin_shell::init())
        .manage(AppState::default())
        .invoke_handler(tauri::generate_handler![
            backend_info,
            layout_state,
            move_workspace,
            close_workspace,
            focus_workspace,
            eject_command,
            restore_command,
            focus_command,
            set_command_width,
            set_menu_collapsed,
            reset_layout
        ])
        .setup(|app| {
            let saved = load_layout(app.handle());
            let mut max_extra = 0;
            for label in saved
                .windows
                .keys()
                .map(String::as_str)
                .chain(saved.command_window.as_deref())
            {
                if let Some(value) = label
                    .strip_prefix("extra-")
                    .and_then(|value| value.parse::<u32>().ok())
                {
                    max_extra = max_extra.max(value);
                }
            }
            *app.state::<AppState>().layout.lock().unwrap() = saved;
            *app.state::<AppState>().next_extra.lock().unwrap() = max_extra + 1;
            ensure_windows(app.handle());

            let token = Uuid::new_v4().to_string();
            let env_path = app
                .path()
                .app_data_dir()
                .map(|dir| dir.join(".env"))
                .unwrap_or_else(|_| PathBuf::from(".env"));
            let env_arg = env_path.to_string_lossy().into_owned();
            let sidecar_command = app
                .shell()
                .sidecar("backend-spike")
                .expect("backend sidecar is not configured")
                .args(["--token", token.as_str(), "--env-file", env_arg.as_str()])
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
                    "open" => show_all_windows(app),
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
                        show_all_windows(tray.app_handle());
                    }
                })
                .build(app)?;

            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                let label = window.label().to_string();
                if label == MAIN {
                    api.prevent_close();
                    let _ = window.hide();
                    return;
                }
                if label.starts_with("extra-") {
                    let app = window.app_handle();
                    {
                        let state = app.state::<AppState>();
                        let mut layout = state.layout.lock().unwrap();
                        if layout.command_window.as_deref() == Some(&label) {
                            layout.command_window = None;
                        }
                        let keys = layout.windows.remove(&label).unwrap_or_default();
                        let main = layout.windows.entry(MAIN.to_string()).or_default();
                        for key in keys {
                            if !main.contains(&key) {
                                main.push(key);
                            }
                        }
                    }
                    publish_layout(app);
                    if let Some(main) = app.get_webview_window(MAIN) {
                        let _ = main.show();
                        let _ = main.set_focus();
                    }
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run(|app_handle, event| {
            if let RunEvent::Exit = event {
                let layout = app_handle
                    .state::<AppState>()
                    .layout
                    .lock()
                    .unwrap()
                    .clone();
                save_layout(app_handle, &layout);
                kill_backend(app_handle);
            }
        });
}

#[cfg(test)]
mod tests {
    use super::*;

    fn locations(layout: &Layout, workspace: &str) -> Vec<String> {
        layout
            .windows
            .iter()
            .filter(|(_, keys)| keys.iter().any(|key| key == workspace))
            .map(|(label, _)| label.clone())
            .collect()
    }

    #[test]
    fn moving_moves_without_duplicating() {
        let mut layout = default_layout();
        move_in_layout(&mut layout, "rules", "extra-1");
        assert_eq!(locations(&layout, "rules"), vec!["extra-1"]);
        assert!(!layout.windows[MAIN].contains(&"rules".to_string()));

        move_in_layout(&mut layout, "rules", MAIN);
        assert_eq!(locations(&layout, "rules"), vec![MAIN]);
        assert!(!layout.windows.contains_key("extra-1"));
    }

    #[test]
    fn close_removes_workspace_and_empty_extra_window() {
        let mut layout = default_layout();
        move_in_layout(&mut layout, "activity", "extra-1");
        close_in_layout(&mut layout, "activity");

        assert!(locations(&layout, "activity").is_empty());
        assert!(!layout.windows.contains_key("extra-1"));
        assert!(layout.windows.contains_key(MAIN));
    }

    #[test]
    fn any_move_sequence_keeps_each_workspace_in_one_window() {
        let mut layout = default_layout();
        move_in_layout(&mut layout, "rules", "extra-1");
        move_in_layout(&mut layout, "activity", "extra-1");
        move_in_layout(&mut layout, "rules", "extra-2");
        close_in_layout(&mut layout, "activity");
        move_in_layout(&mut layout, "assets", "extra-1");
        move_in_layout(&mut layout, "rules", MAIN);
        close_in_layout(&mut layout, "assets");

        for (id, _) in WORKSPACES {
            assert!(
                locations(&layout, id).len() <= 1,
                "{id} is in more than one window"
            );
        }
        assert!(
            layout
                .windows
                .iter()
                .all(|(label, keys)| label == MAIN || !keys.is_empty())
        );
        assert_eq!(locations(&layout, "rules"), vec![MAIN]);
        assert!(locations(&layout, "assets").is_empty());
    }

    #[test]
    fn normalize_layout_keeps_first_copy_only() {
        let mut layout = Layout::default();
        layout
            .windows
            .insert(MAIN.to_string(), vec!["rules".into(), "activity".into()]);
        layout
            .windows
            .insert("extra-1".to_string(), vec!["rules".into(), "assets".into()]);

        let layout = normalize_layout(layout);

        assert_eq!(layout.windows[MAIN], vec!["rules", "activity"]);
        assert_eq!(layout.windows["extra-1"], vec!["assets"]);
        assert_eq!(locations(&layout, "rules"), vec![MAIN]);
    }
}
