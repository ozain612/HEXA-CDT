use serde::Serialize;
use std::{
    collections::{BTreeMap, HashSet},
    fs,
    path::PathBuf,
    sync::Mutex,
};
use tauri::{
    Emitter, Manager, PhysicalPosition, PhysicalSize, RunEvent, WebviewUrl, WebviewWindow,
    WebviewWindowBuilder, Window, WindowEvent,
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

#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
struct Bounds {
    x: i32,
    y: i32,
    width: u32,
    height: u32,
}

#[derive(Clone, Serialize)]
struct Layout {
    windows: BTreeMap<String, Vec<String>>,
    bounds: BTreeMap<String, Bounds>,
    command_window: Option<String>,
    command_width: u16,
    menu_collapsed: bool,
}

impl Default for Layout {
    fn default() -> Self {
        Self {
            windows: BTreeMap::new(),
            bounds: BTreeMap::new(),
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
        [] => "Hexa CDT".into(),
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
    let mut overflow = Vec::new();
    for (label, keys) in layout.windows.iter_mut() {
        if label != MAIN && keys.len() > 1 {
            overflow.extend(keys.split_off(1));
        }
    }
    if !overflow.is_empty() {
        layout
            .windows
            .entry(MAIN.to_string())
            .or_default()
            .extend(overflow);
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
    layout
        .bounds
        .retain(|label, _| label == MAIN || label.starts_with("extra-"));
    for bounds in layout.bounds.values_mut() {
        bounds.width = bounds.width.clamp(320, 10_000);
        bounds.height = bounds.height.clamp(240, 10_000);
    }
    layout.command_width = layout.command_width.clamp(240, 640);
    layout
}

fn bounds_visible(bounds: &Bounds, monitors: &[Bounds]) -> bool {
    monitors.iter().any(|monitor| {
        let left = bounds.x.max(monitor.x);
        let top = bounds.y.max(monitor.y);
        let right = (bounds.x + bounds.width as i32).min(monitor.x + monitor.width as i32);
        let bottom = (bounds.y + bounds.height as i32).min(monitor.y + monitor.height as i32);
        right - left >= 100 && bottom - top >= 100
    })
}

fn center_bounds(bounds: Bounds, monitor: Bounds) -> Bounds {
    let width = bounds.width.min(monitor.width).max(320);
    let height = bounds.height.min(monitor.height).max(240);
    Bounds {
        x: monitor.x + (monitor.width as i32 - width as i32) / 2,
        y: monitor.y + (monitor.height as i32 - height as i32) / 2,
        width,
        height,
    }
}

fn place_bounds(bounds: Bounds, monitors: &[Bounds]) -> Bounds {
    if monitors.is_empty() || bounds_visible(&bounds, monitors) {
        return bounds;
    }
    center_bounds(bounds, monitors[0])
}

fn monitor_bounds(app: &tauri::AppHandle) -> Vec<Bounds> {
    let mut result = Vec::new();
    if let Ok(Some(primary)) = app.primary_monitor() {
        let position = primary.position();
        let size = primary.size();
        result.push(Bounds {
            x: position.x,
            y: position.y,
            width: size.width,
            height: size.height,
        });
    }
    if let Ok(monitors) = app.available_monitors() {
        for monitor in monitors {
            let position = monitor.position();
            let size = monitor.size();
            let bounds = Bounds {
                x: position.x,
                y: position.y,
                width: size.width,
                height: size.height,
            };
            if !result.contains(&bounds) {
                result.push(bounds);
            }
        }
    }
    result
}

fn apply_bounds(window: &WebviewWindow, bounds: Bounds, monitors: &[Bounds]) {
    let bounds = place_bounds(bounds, monitors);
    let _ = window.set_position(PhysicalPosition::new(bounds.x, bounds.y));
    let _ = window.set_size(PhysicalSize::new(bounds.width, bounds.height));
}

fn window_bounds(window: &Window) -> Option<Bounds> {
    if window.is_minimized().unwrap_or(false) {
        return None;
    }
    let position = window.outer_position().ok()?;
    let size = window.outer_size().ok()?;
    Some(Bounds {
        x: position.x,
        y: position.y,
        width: size.width,
        height: size.height,
    })
}

fn save_window_bounds(app: &tauri::AppHandle, label: &str, window: &Window) {
    let Some(bounds) = window_bounds(window) else {
        return;
    };
    let Some(state) = app.try_state::<AppState>() else {
        return;
    };
    let mut layout = state.layout.lock().unwrap();
    layout.bounds.insert(label.to_string(), bounds);
    save_layout(app, &layout);
}

fn layout_path(app: &tauri::AppHandle) -> PathBuf {
    app.path()
        .app_data_dir()
        .map(|dir| dir.join("layout.txt"))
        .unwrap_or_else(|_| PathBuf::from("layout.txt"))
}

fn parse_layout_text(text: &str) -> Option<Layout> {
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
            _ if label.starts_with("bounds_") => {
                let parts: Vec<i64> = value
                    .split(',')
                    .filter_map(|part| part.parse::<i64>().ok())
                    .collect();
                if parts.len() == 4 {
                    layout.bounds.insert(
                        label.trim_start_matches("bounds_").to_string(),
                        Bounds {
                            x: parts[0] as i32,
                            y: parts[1] as i32,
                            width: parts[2].clamp(0, u32::MAX as i64) as u32,
                            height: parts[3].clamp(0, u32::MAX as i64) as u32,
                        },
                    );
                }
            }
            _ => {}
        }
    }
    if !found {
        return None;
    }
    let layout = normalize_layout(layout);
    if layout.command_window.is_none() && layout.windows.values().all(Vec::is_empty) {
        Some(default_layout())
    } else {
        Some(layout)
    }
}

fn layout_text(layout: &Layout) -> String {
    let mut lines: Vec<String> = layout
        .windows
        .iter()
        .map(|(label, keys)| format!("{}={}", label, keys.join(",")))
        .collect();
    for (label, bounds) in &layout.bounds {
        lines.push(format!(
            "bounds_{}={},{},{},{}",
            label, bounds.x, bounds.y, bounds.width, bounds.height
        ));
    }
    if let Some(label) = &layout.command_window {
        lines.push(format!("command={label}"));
    }
    lines.push(format!("command_width={}", layout.command_width));
    lines.push(format!(
        "menu_collapsed={}",
        u8::from(layout.menu_collapsed)
    ));
    lines.join("\n")
}

fn layout_from_text(text: &str) -> Layout {
    parse_layout_text(text).unwrap_or_else(default_layout)
}

fn load_layout(app: &tauri::AppHandle) -> Layout {
    let Ok(text) = fs::read_to_string(layout_path(app)) else {
        return default_layout();
    };
    layout_from_text(&text)
}

fn save_layout(app: &tauri::AppHandle, layout: &Layout) {
    let path = layout_path(app);
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    let _ = fs::write(path, layout_text(layout));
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

fn create_extra_window(
    app: &tauri::AppHandle,
    label: &str,
    title: String,
    bounds: Option<Bounds>,
    monitors: &[Bounds],
) -> Result<(), String> {
    if app.get_webview_window(label).is_some() {
        return Ok(());
    }
    let window =
        WebviewWindowBuilder::new(app, label.to_string(), WebviewUrl::App("index.html".into()))
            .title(title)
            .inner_size(900.0, 700.0)
            .build()
            .map_err(|error| error.to_string())?;
    if let Some(bounds) = bounds {
        apply_bounds(&window, bounds, monitors);
    }
    Ok(())
}

fn ensure_windows(app: &tauri::AppHandle) {
    let layout = app.state::<AppState>().layout.lock().unwrap().clone();
    let monitors = monitor_bounds(app);
    for (label, keys) in &layout.windows {
        if label != MAIN {
            let _ = create_extra_window(
                app,
                label,
                window_title(keys),
                layout.bounds.get(label).copied(),
                &monitors,
            );
        }
    }
    if let Some(label) = &layout.command_window {
        let _ = create_extra_window(
            app,
            label,
            COMMAND.to_string(),
            layout.bounds.get(label).copied(),
            &monitors,
        );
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
        layout.bounds.remove(&label);
    }
}

fn move_in_layout(layout: &mut Layout, workspace: &str, target: &str) -> bool {
    if target != MAIN {
        if let Some(keys) = layout.windows.get(target) {
            if !keys.is_empty() && !keys.iter().any(|key| key == workspace) {
                return false;
            }
        }
    }
    remove_from_layout(layout, workspace);
    let keys = layout.windows.entry(target.to_string()).or_default();
    if !keys.iter().any(|key| key == workspace) {
        keys.push(workspace.to_string());
    }
    remove_empty_extras(layout);
    true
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
        if !move_in_layout(&mut layout, &workspace, &target) {
            return Err("extra windows hold one sub window".into());
        }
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
fn restart_app(app: tauri::AppHandle) {
    kill_backend(&app);
    app.restart();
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
    if let Some(window) = app.get_webview_window(MAIN) {
        let default_bounds = Bounds {
            x: 0,
            y: 0,
            width: 1200,
            height: 800,
        };
        let monitors = monitor_bounds(&app);
        let placed = monitors
            .first()
            .map(|monitor| center_bounds(default_bounds, *monitor))
            .unwrap_or(default_bounds);
        let _ = window.set_size(PhysicalSize::new(placed.width, placed.height));
        let _ = window.set_position(PhysicalPosition::new(placed.x, placed.y));
        app.state::<AppState>()
            .layout
            .lock()
            .unwrap()
            .bounds
            .insert(MAIN.to_string(), placed);
    }
    ensure_windows(&app);
    publish_layout(&app);
    Ok(())
}

#[tauri::command]
fn latency_log(app: tauri::AppHandle, line: String) -> Result<(), String> {
    if std::env::var("TDPRT_DEV_LATENCY_LOG").is_err() {
        return Ok(());
    }
    if line.len() > 512 || line.contains('\n') || line.contains('\r') {
        return Err("invalid latency line".to_string());
    }
    let dir = app.path().app_data_dir().map_err(|err| err.to_string())?;
    fs::create_dir_all(&dir).map_err(|err| err.to_string())?;
    use std::io::Write;
    let mut file = fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(dir.join("latency-dev.jsonl"))
        .map_err(|err| err.to_string())?;
    writeln!(file, "{line}").map_err(|err| err.to_string())?;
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
            reset_layout,
            restart_app,
            latency_log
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
            let main_bounds = saved.bounds.get(MAIN).copied();
            *app.state::<AppState>().layout.lock().unwrap() = saved;
            *app.state::<AppState>().next_extra.lock().unwrap() = max_extra + 1;
            if let (Some(window), Some(bounds)) = (app.get_webview_window(MAIN), main_bounds) {
                apply_bounds(&window, bounds, &monitor_bounds(app.handle()));
            }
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
                .tooltip("Hexa CDT")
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
            let label = window.label().to_string();
            if matches!(event, WindowEvent::Moved(_) | WindowEvent::Resized(_)) {
                if label == MAIN || label.starts_with("extra-") {
                    save_window_bounds(window.app_handle(), &label, window);
                }
                return;
            }
            if let WindowEvent::CloseRequested { api, .. } = event {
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
                        layout.bounds.remove(&label);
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
                {
                    let state = app_handle.state::<AppState>();
                    let mut layout = state.layout.lock().unwrap();
                    for (label, window) in app_handle.webview_windows() {
                        if label != MAIN && !label.starts_with("extra-") {
                            continue;
                        }
                        if window.is_minimized().unwrap_or(false) {
                            continue;
                        }
                        let (Ok(position), Ok(size)) =
                            (window.outer_position(), window.outer_size())
                        else {
                            continue;
                        };
                        layout.bounds.insert(
                            label,
                            Bounds {
                                x: position.x,
                                y: position.y,
                                width: size.width,
                                height: size.height,
                            },
                        );
                    }
                    save_layout(app_handle, &layout);
                }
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
        assert!(move_in_layout(&mut layout, "rules", "extra-1"));
        assert_eq!(locations(&layout, "rules"), vec!["extra-1"]);
        assert!(!layout.windows[MAIN].contains(&"rules".to_string()));

        assert!(move_in_layout(&mut layout, "rules", MAIN));
        assert_eq!(locations(&layout, "rules"), vec![MAIN]);
        assert!(!layout.windows.contains_key("extra-1"));
    }

    #[test]
    fn extra_window_holds_one_workspace() {
        let mut layout = default_layout();
        assert!(move_in_layout(&mut layout, "rules", "extra-1"));
        assert!(!move_in_layout(&mut layout, "activity", "extra-1"));

        assert_eq!(layout.windows["extra-1"], vec!["rules"]);
        assert_eq!(locations(&layout, "activity"), vec![MAIN]);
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
                .all(|(label, keys)| label == MAIN || keys.len() == 1)
        );
        assert_eq!(locations(&layout, "rules"), vec![MAIN]);
        assert!(locations(&layout, "assets").is_empty());
    }

    #[test]
    fn layout_file_round_trips_bounds() {
        let mut layout = default_layout();
        layout.bounds.insert(
            MAIN.to_string(),
            Bounds {
                x: 100,
                y: 200,
                width: 1200,
                height: 800,
            },
        );
        layout.bounds.insert(
            "extra-1".to_string(),
            Bounds {
                x: 1500,
                y: 50,
                width: 900,
                height: 700,
            },
        );

        let parsed = parse_layout_text(&layout_text(&layout)).unwrap();

        assert_eq!(parsed.bounds, layout.bounds);
        assert_eq!(parsed.windows, layout.windows);
    }

    #[test]
    fn missing_monitor_centers_the_window() {
        let monitors = vec![Bounds {
            x: 0,
            y: 0,
            width: 1920,
            height: 1080,
        }];
        let saved = Bounds {
            x: 5000,
            y: 5000,
            width: 900,
            height: 700,
        };

        let placed = place_bounds(saved, &monitors);

        assert_eq!(placed.x, 510);
        assert_eq!(placed.y, 190);
        assert_eq!(placed.width, 900);
        assert_eq!(placed.height, 700);
        assert!(bounds_visible(&placed, &monitors));
    }

    #[test]
    fn visible_monitor_keeps_the_saved_position() {
        let monitors = vec![Bounds {
            x: 0,
            y: 0,
            width: 1920,
            height: 1080,
        }];
        let saved = Bounds {
            x: 300,
            y: 200,
            width: 800,
            height: 600,
        };

        assert_eq!(place_bounds(saved, &monitors), saved);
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

    #[test]
    fn normalize_layout_splits_multi_workspace_extra_windows() {
        let mut layout = Layout::default();
        layout
            .windows
            .insert(MAIN.to_string(), vec!["assets".into()]);
        layout.windows.insert(
            "extra-1".to_string(),
            vec!["rules".into(), "activity".into()],
        );

        let layout = normalize_layout(layout);

        assert_eq!(layout.windows["extra-1"], vec!["rules"]);
        assert_eq!(layout.windows[MAIN], vec!["assets", "activity"]);
    }

    #[test]
    fn old_layout_file_loads_without_new_fields() {
        let layout = layout_from_text("main=rules,activity\nextra-1=assets");

        assert_eq!(layout.windows[MAIN], vec!["rules", "activity"]);
        assert_eq!(layout.windows["extra-1"], vec!["assets"]);
        assert_eq!(layout.command_width, DEFAULT_COMMAND_WIDTH);
        assert!(!layout.menu_collapsed);
    }

    #[test]
    fn corrupt_layout_file_falls_back_to_default() {
        let layout = layout_from_text("this is not a layout");

        assert_eq!(layout.windows.len(), 1);
        assert_eq!(layout.windows[MAIN], vec!["rules", "activity"]);
    }
}
