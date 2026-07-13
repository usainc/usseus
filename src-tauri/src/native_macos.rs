// SPDX-License-Identifier: AGPL-3.0-or-later

use std::{
    env, fs, path::PathBuf, process::Command, sync::atomic::Ordering, thread, time::Duration,
};

use tauri::{
    menu::{AboutMetadata, Menu, MenuBuilder, MenuEvent, MenuItemBuilder, SubmenuBuilder},
    webview::PageLoadEvent,
    App, AppHandle, Manager, RunEvent, WebviewUrl, WebviewWindow, WebviewWindowBuilder, Window,
    WindowEvent, Wry,
};

use super::{
    choose_loopback_port, health_check, start_backend, stop_backend, stop_child, wait_for_backend,
    BackendState, NativeResult, STARTUP_TIMEOUT,
};

const STARTUP_LABEL: &str = "startup";
const MAIN_LABEL: &str = "main";
const DIAGNOSTICS_LABEL: &str = "diagnostics";
const HEALTH_MONITOR_INTERVAL: Duration = Duration::from_secs(3);
const HEALTH_FAILURE_LIMIT: u8 = 3;
const DOCS_URL: &str = "https://github.com/usainc/usseus";
const ISSUES_URL: &str = "https://github.com/usainc/usseus/issues";

const MENU_SETTINGS: &str = "settings";
const MENU_RELOAD: &str = "reload";
const MENU_ACTUAL_SIZE: &str = "actual-size";
const MENU_ZOOM_IN: &str = "zoom-in";
const MENU_ZOOM_OUT: &str = "zoom-out";
const MENU_DOCUMENTATION: &str = "documentation";
const MENU_REPORT_ISSUE: &str = "report-issue";
const MENU_DIAGNOSTICS: &str = "diagnostics";

pub fn build_menu(app: &AppHandle) -> tauri::Result<Menu<Wry>> {
    let version = app.package_info().version.to_string();
    let about = AboutMetadata {
        name: Some("UsSeus".into()),
        version: Some(version),
        credits: Some(
            "Private, local-first AI workspace.\n\nLicensed under AGPL-3.0-or-later.\nBased on Odysseus."
                .into(),
        ),
        copyright: Some("UsSeus contributors".into()),
        icon: app.default_window_icon().cloned(),
        ..Default::default()
    };

    let settings = MenuItemBuilder::with_id(MENU_SETTINGS, "Settings…")
        .accelerator("CmdOrCtrl+,")
        .build(app)?;
    let reload = MenuItemBuilder::with_id(MENU_RELOAD, "Reload")
        .accelerator("CmdOrCtrl+R")
        .build(app)?;
    let actual_size = MenuItemBuilder::with_id(MENU_ACTUAL_SIZE, "Actual Size")
        .accelerator("CmdOrCtrl+0")
        .build(app)?;
    let zoom_in = MenuItemBuilder::with_id(MENU_ZOOM_IN, "Zoom In")
        .accelerator("CmdOrCtrl++")
        .build(app)?;
    let zoom_out = MenuItemBuilder::with_id(MENU_ZOOM_OUT, "Zoom Out")
        .accelerator("CmdOrCtrl+-")
        .build(app)?;
    let documentation =
        MenuItemBuilder::with_id(MENU_DOCUMENTATION, "UsSeus Documentation").build(app)?;
    let report_issue = MenuItemBuilder::with_id(MENU_REPORT_ISSUE, "Report an Issue").build(app)?;
    let diagnostics =
        MenuItemBuilder::with_id(MENU_DIAGNOSTICS, "UsSeus Diagnostics…").build(app)?;

    let application = SubmenuBuilder::new(app, "UsSeus")
        .about_with_text("About UsSeus", Some(about))
        .separator()
        .item(&settings)
        .separator()
        .services()
        .separator()
        .hide_with_text("Hide UsSeus")
        .hide_others()
        .show_all()
        .separator()
        .quit_with_text("Quit UsSeus")
        .build()?;
    let file = SubmenuBuilder::new(app, "File").close_window().build()?;
    let edit = SubmenuBuilder::new(app, "Edit")
        .undo()
        .redo()
        .separator()
        .cut()
        .copy()
        .paste()
        .select_all()
        .build()?;
    let view = SubmenuBuilder::new(app, "View")
        .item(&reload)
        .separator()
        .item(&actual_size)
        .item(&zoom_in)
        .item(&zoom_out)
        .separator()
        .fullscreen_with_text("Enter Full Screen")
        .build()?;
    let window = SubmenuBuilder::new(app, "Window")
        .minimize()
        .maximize_with_text("Zoom")
        .separator()
        .bring_all_to_front()
        .build()?;
    let help = SubmenuBuilder::new(app, "Help")
        .item(&documentation)
        .item(&report_issue)
        .separator()
        .item(&diagnostics)
        .build()?;

    MenuBuilder::new(app)
        .item(&application)
        .item(&file)
        .item(&edit)
        .item(&view)
        .item(&window)
        .item(&help)
        .build()
}

pub fn handle_menu_event(app: &AppHandle, event: MenuEvent) {
    match event.id().as_ref() {
        MENU_SETTINGS => show_settings(app),
        MENU_RELOAD => {
            if let Some(window) = app.get_webview_window(MAIN_LABEL) {
                let _ = window.reload();
            }
        }
        MENU_ACTUAL_SIZE => set_zoom(app, 1.0),
        MENU_ZOOM_IN => adjust_zoom(app, 0.1),
        MENU_ZOOM_OUT => adjust_zoom(app, -0.1),
        MENU_DOCUMENTATION => open_approved_url(DOCS_URL),
        MENU_REPORT_ISSUE => open_approved_url(ISSUES_URL),
        MENU_DIAGNOSTICS => show_diagnostics(app),
        _ => {}
    }
}

pub fn setup(app: &mut App) -> NativeResult<()> {
    ensure_startup_window(app.handle())?;
    begin_backend_start(app.handle().clone());
    Ok(())
}

pub fn handle_window_event(window: &Window, event: &WindowEvent) {
    if !matches!(
        event,
        WindowEvent::CloseRequested { .. } | WindowEvent::Destroyed
    ) {
        return;
    }

    if matches!(window.label(), MAIN_LABEL | STARTUP_LABEL) {
        stop_all(window.app_handle());
        window.app_handle().exit(0);
    }
}

pub fn handle_run_event(app: &AppHandle, event: &RunEvent) {
    match event {
        RunEvent::ExitRequested { .. } | RunEvent::Exit => stop_all(app),
        RunEvent::Reopen { .. } => focus_existing_window(app),
        _ => {}
    }
}

pub fn focus_existing_window(app: &AppHandle) {
    for label in [STARTUP_LABEL, MAIN_LABEL, DIAGNOSTICS_LABEL] {
        if let Some(window) = app.get_webview_window(label) {
            if window.is_visible().unwrap_or(false) {
                let _ = window.unminimize();
                let _ = window.show();
                let _ = window.set_focus();
                return;
            }
        }
    }

    for label in [MAIN_LABEL, STARTUP_LABEL, DIAGNOSTICS_LABEL] {
        if let Some(window) = app.get_webview_window(label) {
            let _ = window.unminimize();
            let _ = window.show();
            let _ = window.set_focus();
            return;
        }
    }
}

fn ensure_startup_window(app: &AppHandle) -> tauri::Result<WebviewWindow> {
    if let Some(window) = app.get_webview_window(STARTUP_LABEL) {
        let _ = window.show();
        let _ = window.set_focus();
        return Ok(window);
    }

    WebviewWindowBuilder::new(app, STARTUP_LABEL, WebviewUrl::App("startup.html".into()))
        .title("UsSeus")
        .inner_size(560.0, 400.0)
        .resizable(false)
        .center()
        .on_page_load(handle_startup_page_load)
        .build()
}

fn handle_startup_page_load(window: WebviewWindow, payload: tauri::webview::PageLoadPayload<'_>) {
    if payload.event() != PageLoadEvent::Finished {
        return;
    }

    let action = payload
        .url()
        .query_pairs()
        .find(|(key, _)| key == "action")
        .map(|(_, value)| value.into_owned());
    match action.as_deref() {
        Some("retry") => begin_backend_start(window.app_handle().clone()),
        Some("quit") => {
            stop_all(window.app_handle());
            window.app_handle().exit(0);
        }
        _ => {}
    }
}

fn begin_backend_start(app: AppHandle) {
    let state = app.state::<BackendState>();
    if state
        .starting
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return;
    }

    let generation = state.generation.fetch_add(1, Ordering::SeqCst) + 1;
    if let Ok(mut child) = state.child.lock() {
        if let Some(child) = child.take() {
            stop_child(child);
        }
    }
    if let Ok(mut port) = state.port.lock() {
        *port = None;
    }
    if let Ok(window) = ensure_startup_window(&app) {
        let _ = window
            .eval("if (!window.setStartupStage) { window.location.replace('startup.html'); }");
    }
    update_startup_stage(&app, "starting");

    thread::spawn(move || run_backend_attempt(app, generation));
}

fn run_backend_attempt(app: AppHandle, generation: u64) {
    let runtime_dir = match prepare_runtime_dir(&app) {
        Ok(path) => path,
        Err(_) => {
            fail_attempt(&app, generation, "runtime-directory", None, None);
            return;
        }
    };

    let Some(port) = choose_loopback_port() else {
        fail_attempt(&app, generation, "no-safe-port", None, None);
        return;
    };

    update_startup_stage(&app, "preparing");
    let mut backend = match start_backend(&app, port, &runtime_dir) {
        Ok(backend) => backend,
        Err(_) => {
            fail_attempt(&app, generation, "backend-spawn", Some(port), None);
            return;
        }
    };

    if !wait_for_backend(&mut backend, port, STARTUP_TIMEOUT) {
        let reason = if backend.has_exited() {
            "backend-exited"
        } else {
            "health-timeout"
        };
        fail_attempt(&app, generation, reason, Some(port), Some(backend.child));
        return;
    }

    let state = app.state::<BackendState>();
    if state.generation.load(Ordering::SeqCst) != generation {
        stop_child(backend.child);
        return;
    }

    let terminated = backend.terminated.clone();
    if let Ok(mut child) = state.child.lock() {
        *child = Some(backend.child);
    } else {
        state.starting.store(false, Ordering::SeqCst);
        show_startup_error(&app, "backend-state", Some(port));
        return;
    }
    if let Ok(mut selected_port) = state.port.lock() {
        *selected_port = Some(port);
    }
    if let Ok(mut last_error) = state.last_error.lock() {
        *last_error = None;
    }
    state.starting.store(false, Ordering::SeqCst);

    update_startup_stage(&app, "opening");
    if show_main_window(&app, port).is_err() {
        recover_from_backend_failure(&app, generation, "window-create", Some(port));
        return;
    }

    monitor_backend(app, generation, port, terminated);
}

fn prepare_runtime_dir(app: &AppHandle) -> NativeResult<PathBuf> {
    let path = app.path().app_data_dir()?;
    fs::create_dir_all(&path)?;
    use std::os::unix::fs::PermissionsExt;
    fs::set_permissions(&path, fs::Permissions::from_mode(0o700))?;
    Ok(path)
}

fn show_main_window(app: &AppHandle, port: u16) -> tauri::Result<()> {
    let parsed_url = url::Url::parse(&format!("http://127.0.0.1:{port}/"))
        .map_err(|_| tauri::Error::AssetNotFound("main-url".into()))?;

    if let Some(window) = app.get_webview_window(MAIN_LABEL) {
        window.navigate(parsed_url)?;
        return Ok(());
    }

    WebviewWindowBuilder::new(app, MAIN_LABEL, WebviewUrl::External(parsed_url))
        .title("UsSeus")
        .inner_size(1280.0, 860.0)
        .min_inner_size(960.0, 640.0)
        .visible(false)
        .on_page_load(|window, payload| {
            if payload.event() == PageLoadEvent::Finished {
                if let Some(startup) = window.app_handle().get_webview_window(STARTUP_LABEL) {
                    let _ = startup.hide();
                }
                let _ = window.show();
                let _ = window.set_focus();
            }
        })
        .build()?;
    Ok(())
}

fn fail_attempt(
    app: &AppHandle,
    generation: u64,
    reason: &str,
    port: Option<u16>,
    child: Option<super::BackendChild>,
) {
    if let Some(child) = child {
        stop_child(child);
    }
    let state = app.state::<BackendState>();
    if state.generation.load(Ordering::SeqCst) != generation {
        return;
    }
    state.starting.store(false, Ordering::SeqCst);
    if let Ok(mut last_error) = state.last_error.lock() {
        *last_error = Some(reason.to_string());
    }
    show_startup_error(app, reason, port);
}

fn monitor_backend(
    app: AppHandle,
    generation: u64,
    port: u16,
    terminated: std::sync::Arc<std::sync::atomic::AtomicBool>,
) {
    thread::spawn(move || {
        let mut health_failures = 0_u8;
        loop {
            thread::sleep(HEALTH_MONITOR_INTERVAL);
            let state = app.state::<BackendState>();
            if state.generation.load(Ordering::SeqCst) != generation {
                return;
            }

            if terminated.load(Ordering::SeqCst) {
                recover_from_backend_failure(&app, generation, "backend-unavailable", Some(port));
                return;
            }

            if health_check(port) {
                health_failures = 0;
            } else {
                health_failures += 1;
                if health_failures >= HEALTH_FAILURE_LIMIT {
                    recover_from_backend_failure(
                        &app,
                        generation,
                        "backend-unavailable",
                        Some(port),
                    );
                    return;
                }
            }
        }
    });
}

fn recover_from_backend_failure(app: &AppHandle, generation: u64, reason: &str, port: Option<u16>) {
    let state = app.state::<BackendState>();
    if state
        .generation
        .compare_exchange(
            generation,
            generation + 1,
            Ordering::SeqCst,
            Ordering::SeqCst,
        )
        .is_err()
    {
        return;
    }

    state.starting.store(false, Ordering::SeqCst);
    if let Ok(mut child) = state.child.lock() {
        if let Some(child) = child.take() {
            stop_child(child);
        }
    }
    if let Ok(mut selected_port) = state.port.lock() {
        *selected_port = None;
    }
    if let Ok(mut last_error) = state.last_error.lock() {
        *last_error = Some(reason.to_string());
    }
    if let Some(main) = app.get_webview_window(MAIN_LABEL) {
        let _ = main.hide();
    }
    show_startup_error(app, reason, port);
}

fn show_startup_error(app: &AppHandle, reason: &str, port: Option<u16>) {
    let path = diagnostics_page_path(app, "startup-error.html", reason, port, "unavailable");
    let window = match ensure_startup_window(app) {
        Ok(window) => window,
        Err(_) => {
            stop_all(app);
            app.exit(1);
            return;
        }
    };
    let script = format!("window.location.replace({path:?});");
    let _ = window.eval(script);
    let _ = window.show();
    let _ = window.set_focus();
}

fn update_startup_stage(app: &AppHandle, stage: &str) {
    if let Some(window) = app.get_webview_window(STARTUP_LABEL) {
        let script = format!("window.setStartupStage && window.setStartupStage({stage:?});");
        let _ = window.eval(script);
    }
}

fn show_settings(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(MAIN_LABEL) {
        let _ = window.show();
        let _ = window.set_focus();
        let _ = window.eval(
            "(document.getElementById('user-bar-settings') || document.getElementById('rail-settings'))?.click();",
        );
    }
}

fn adjust_zoom(app: &AppHandle, amount: f64) {
    let state = app.state::<BackendState>();
    let next = state
        .zoom
        .lock()
        .map(|zoom| (*zoom + amount).clamp(0.5, 2.0))
        .unwrap_or(1.0);
    set_zoom(app, next);
}

fn set_zoom(app: &AppHandle, scale: f64) {
    let state = app.state::<BackendState>();
    if let Ok(mut zoom) = state.zoom.lock() {
        *zoom = scale;
    }
    if let Some(window) = app.get_webview_window(MAIN_LABEL) {
        let _ = window.set_zoom(scale);
    }
}

fn show_diagnostics(app: &AppHandle) {
    let port = app
        .state::<BackendState>()
        .port
        .lock()
        .ok()
        .and_then(|port| *port);
    let health = port
        .map(|port| {
            if health_check(port) {
                "healthy"
            } else {
                "unavailable"
            }
        })
        .unwrap_or("unavailable");
    let last_error = app
        .state::<BackendState>()
        .last_error
        .lock()
        .ok()
        .and_then(|error| error.clone())
        .unwrap_or_else(|| "none".into());
    let path = diagnostics_page_path(app, "native-diagnostics.html", &last_error, port, health);

    if let Some(window) = app.get_webview_window(DIAGNOSTICS_LABEL) {
        let script = format!("window.location.replace({path:?});");
        let _ = window.eval(script);
        let _ = window.show();
        let _ = window.set_focus();
        return;
    }

    let _ = WebviewWindowBuilder::new(app, DIAGNOSTICS_LABEL, WebviewUrl::App(path.into()))
        .title("UsSeus Diagnostics")
        .inner_size(580.0, 520.0)
        .min_inner_size(520.0, 460.0)
        .on_page_load(|window, payload| {
            if payload.event() == PageLoadEvent::Finished
                && payload
                    .url()
                    .query_pairs()
                    .any(|(key, value)| key == "action" && value == "close")
            {
                let _ = window.close();
            }
        })
        .build();
}

fn diagnostics_page_path(
    app: &AppHandle,
    page: &str,
    error: &str,
    port: Option<u16>,
    health: &str,
) -> String {
    let mut serializer = url::form_urlencoded::Serializer::new(String::new());
    serializer.append_pair("version", &app.package_info().version.to_string());
    serializer.append_pair("os", &macos_version());
    serializer.append_pair("arch", env::consts::ARCH);
    serializer.append_pair(
        "port",
        &port
            .map(|port| port.to_string())
            .unwrap_or_else(|| "none".into()),
    );
    serializer.append_pair("health", health);
    serializer.append_pair("mcp", "disabled");
    serializer.append_pair("error", sanitize_error_code(error));
    format!("{page}?{}", serializer.finish())
}

fn sanitize_error_code(error: &str) -> &str {
    match error {
        "none"
        | "runtime-directory"
        | "no-safe-port"
        | "backend-spawn"
        | "backend-exited"
        | "health-timeout"
        | "backend-unavailable"
        | "backend-state"
        | "window-create" => error,
        _ => "backend-unavailable",
    }
}

fn macos_version() -> String {
    Command::new("/usr/bin/sw_vers")
        .arg("-productVersion")
        .output()
        .ok()
        .filter(|output| output.status.success())
        .and_then(|output| String::from_utf8(output.stdout).ok())
        .map(|version| version.trim().to_string())
        .filter(|version| !version.is_empty())
        .unwrap_or_else(|| "unknown".into())
}

fn open_approved_url(url: &str) {
    if matches!(url, DOCS_URL | ISSUES_URL) {
        let _ = Command::new("/usr/bin/open").arg(url).spawn();
    }
}

fn stop_all(app: &AppHandle) {
    let state = app.state::<BackendState>();
    state.generation.fetch_add(1, Ordering::SeqCst);
    state.starting.store(false, Ordering::SeqCst);
    stop_backend(app);
}

#[cfg(test)]
mod tests {
    use super::sanitize_error_code;

    #[test]
    fn startup_error_codes_are_allowlisted() {
        assert_eq!(sanitize_error_code("health-timeout"), "health-timeout");
        assert_eq!(sanitize_error_code("token=secret"), "backend-unavailable");
        assert_eq!(
            sanitize_error_code("/Users/example/project"),
            "backend-unavailable"
        );
    }
}
