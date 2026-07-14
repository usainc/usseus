#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::{
    env,
    io::{Read, Write},
    net::{TcpListener, TcpStream},
    path::Path,
    process::{Child, Command},
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex,
    },
    thread,
    time::{Duration, Instant},
};

#[cfg(not(target_os = "macos"))]
use std::{fs, path::PathBuf};

use tauri::Manager;
#[cfg(not(target_os = "macos"))]
use tauri::{webview::PageLoadEvent, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent};

#[cfg(target_os = "macos")]
mod native_macos;

use tauri_plugin_shell::{
    process::{CommandChild, CommandEvent},
    ShellExt,
};

#[cfg(target_os = "macos")]
use std::sync::atomic::AtomicU64;

const DEFAULT_PORT: u16 = 7001;
const MAX_FALLBACK_PORT: u16 = 7099;
const STARTUP_TIMEOUT: Duration = Duration::from_secs(90);
const SIDECAR_NAME: &str = "UsSeusBackend";
type NativeResult<T> = Result<T, Box<dyn std::error::Error>>;

struct BackendState {
    child: Mutex<Option<BackendChild>>,
    port: Mutex<Option<u16>>,
    starting: AtomicBool,
    #[cfg(target_os = "macos")]
    generation: AtomicU64,
    #[cfg(target_os = "macos")]
    last_error: Mutex<Option<String>>,
    #[cfg(target_os = "macos")]
    zoom: Mutex<f64>,
}

enum BackendChild {
    Standard(Child),
    Sidecar(CommandChild),
}

struct RunningBackend {
    child: BackendChild,
    terminated: Arc<AtomicBool>,
}

impl RunningBackend {
    fn has_exited(&mut self) -> bool {
        match &mut self.child {
            BackendChild::Standard(child) => child.try_wait().ok().flatten().is_some(),
            BackendChild::Sidecar(_) => self.terminated.load(Ordering::SeqCst),
        }
    }
}

fn main() {
    let builder = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            #[cfg(target_os = "macos")]
            native_macos::focus_existing_window(app);

            #[cfg(not(target_os = "macos"))]
            focus_existing_non_macos_window(app);
        }));

    #[cfg(target_os = "macos")]
    let builder = {
        builder
            .menu(native_macos::build_menu)
            .on_menu_event(native_macos::handle_menu_event)
    };

    let app = builder
        .manage(BackendState {
            child: Mutex::new(None),
            port: Mutex::new(None),
            starting: AtomicBool::new(false),
            #[cfg(target_os = "macos")]
            generation: AtomicU64::new(0),
            #[cfg(target_os = "macos")]
            last_error: Mutex::new(None),
            #[cfg(target_os = "macos")]
            zoom: Mutex::new(1.0),
        })
        .setup(|app| {
            #[cfg(target_os = "macos")]
            native_macos::setup(app)?;

            #[cfg(not(target_os = "macos"))]
            setup_non_macos(app)?;

            Ok(())
        })
        .on_window_event(|window, event| {
            #[cfg(target_os = "macos")]
            native_macos::handle_window_event(window, event);

            #[cfg(not(target_os = "macos"))]
            if matches!(event, WindowEvent::CloseRequested { .. }) {
                stop_backend(window.app_handle());
                window.app_handle().exit(0);
            }
        })
        .build(tauri::generate_context!())
        .expect("failed to build UsSeus native shell");

    app.run(|app_handle, event| {
        #[cfg(target_os = "macos")]
        native_macos::handle_run_event(app_handle, &event);

        #[cfg(not(target_os = "macos"))]
        if matches!(
            event,
            tauri::RunEvent::ExitRequested { .. } | tauri::RunEvent::Exit
        ) {
            stop_backend(app_handle);
        }
    });
}

#[cfg(not(target_os = "macos"))]
fn setup_non_macos(app: &mut tauri::App) -> NativeResult<()> {
    launch_non_macos_backend(app.handle())
}

#[cfg(not(target_os = "macos"))]
fn launch_non_macos_backend(app: &tauri::AppHandle) -> NativeResult<()> {
    let runtime_dir = match prepare_runtime_dir(app) {
        Ok(path) => path,
        Err(_) => {
            show_startup_error(app, "runtime-directory")?;
            return Ok(());
        }
    };

    let Some(port) = choose_loopback_port() else {
        show_startup_error(app, "no-safe-port")?;
        return Ok(());
    };

    let mut backend = match start_backend(app, port, &runtime_dir) {
        Ok(child) => child,
        Err(_) => {
            show_startup_error(app, "backend-spawn")?;
            return Ok(());
        }
    };

    let ready = wait_for_backend(&mut backend, port, STARTUP_TIMEOUT);
    if !ready {
        let reason = if backend.has_exited() {
            "backend-exited"
        } else {
            "health-timeout"
        };
        stop_child(backend.child);
        show_startup_error(app, reason)?;
        return Ok(());
    }

    let state = app.state::<BackendState>();
    *state
        .child
        .lock()
        .map_err(|_| io_error("Backend state lock poisoned"))? = Some(backend.child);
    *state
        .port
        .lock()
        .map_err(|_| io_error("Backend port lock poisoned"))? = Some(port);

    let url = format!("http://127.0.0.1:{port}/");
    let parsed_url = url::Url::parse(&url)?;
    if let Err(error) = WebviewWindowBuilder::new(app, "main", WebviewUrl::External(parsed_url))
        .title("UsSeus")
        .inner_size(1280.0, 860.0)
        .min_inner_size(960.0, 640.0)
        .build()
    {
        stop_backend(app);
        return Err(error.into());
    }
    if let Some(error_window) = app.get_webview_window("startup-error") {
        let _ = error_window.hide();
    }
    Ok(())
}

fn io_error(message: &str) -> std::io::Error {
    std::io::Error::new(std::io::ErrorKind::Other, message)
}

#[cfg(not(target_os = "macos"))]
fn prepare_runtime_dir(app: &tauri::AppHandle) -> NativeResult<PathBuf> {
    let path = app.path().app_data_dir()?;
    fs::create_dir_all(&path)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&path, fs::Permissions::from_mode(0o700))?;
    }
    Ok(path)
}

#[cfg(not(target_os = "macos"))]
fn show_startup_error(app: &tauri::AppHandle, reason: &str) -> tauri::Result<()> {
    let path = format!("startup-error.html?reason={reason}");
    if let Some(window) = app.get_webview_window("startup-error") {
        let script = format!("window.location.replace({path:?});");
        let _ = window.eval(script);
        let _ = window.show();
        let _ = window.set_focus();
        return Ok(());
    }
    WebviewWindowBuilder::new(app, "startup-error", WebviewUrl::App(path.into()))
        .title("UsSeus")
        .inner_size(640.0, 460.0)
        .on_page_load(handle_non_macos_error_page_load)
        .build()?;
    Ok(())
}

#[cfg(not(target_os = "macos"))]
fn handle_non_macos_error_page_load(
    window: WebviewWindow,
    payload: tauri::webview::PageLoadPayload<'_>,
) {
    if payload.event() != PageLoadEvent::Finished {
        return;
    }
    let action = payload
        .url()
        .query_pairs()
        .find(|(key, _)| key == "action")
        .map(|(_, value)| value.into_owned());
    match action.as_deref() {
        Some("retry") => begin_non_macos_backend_start(window.app_handle().clone()),
        Some("quit") => {
            stop_backend(window.app_handle());
            window.app_handle().exit(0);
        }
        _ => {}
    }
}

#[cfg(not(target_os = "macos"))]
fn begin_non_macos_backend_start(app: tauri::AppHandle) {
    let state = app.state::<BackendState>();
    if state
        .starting
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return;
    }
    thread::spawn(move || {
        stop_backend(&app);
        if launch_non_macos_backend(&app).is_err() {
            let _ = show_startup_error(&app, "backend-state");
        }
        app.state::<BackendState>()
            .starting
            .store(false, Ordering::SeqCst);
    });
}

#[cfg(not(target_os = "macos"))]
fn focus_existing_non_macos_window(app: &tauri::AppHandle) {
    for label in ["main", "startup-error"] {
        if let Some(window) = app.get_webview_window(label) {
            let _ = window.show();
            let _ = window.unminimize();
            let _ = window.set_focus();
            return;
        }
    }
}

fn choose_loopback_port() -> Option<u16> {
    (DEFAULT_PORT..=MAX_FALLBACK_PORT).find(|port| {
        TcpListener::bind(("127.0.0.1", *port))
            .map(|listener| {
                drop(listener);
                true
            })
            .unwrap_or(false)
    })
}

fn start_backend(
    app: &tauri::AppHandle,
    port: u16,
    runtime_dir: &Path,
) -> NativeResult<RunningBackend> {
    if let Some(mut command) = development_override_command() {
        configure_standard_command(&mut command, port, runtime_dir);
        let child = command
            .spawn()
            .map_err(|_| io_error("Backend override failed to start"))?;
        return Ok(RunningBackend {
            child: BackendChild::Standard(child),
            terminated: Arc::new(AtomicBool::new(false)),
        });
    }

    #[cfg(any(target_os = "macos", target_os = "windows"))]
    {
        let command = app
            .shell()
            .sidecar(SIDECAR_NAME)?
            .current_dir(runtime_dir)
            .env("APP_BIND", "127.0.0.1")
            .env("APP_PORT", port.to_string())
            .env("AUTH_ENABLED", "true")
            .env("LOCALHOST_BYPASS", "false")
            .env("SHELL_ENABLED", "false")
            .env("ODYSSEUS_DISABLE_MCP", "true")
            .env("ODYSSEUS_DATA_DIR", runtime_dir)
            .env("USSEUS_NATIVE_SHELL", "1");
        let (mut events, child) = command.spawn()?;
        let terminated = Arc::new(AtomicBool::new(false));
        let event_flag = Arc::clone(&terminated);
        tauri::async_runtime::spawn(async move {
            while let Some(event) = events.recv().await {
                if matches!(event, CommandEvent::Terminated(_) | CommandEvent::Error(_)) {
                    event_flag.store(true, Ordering::SeqCst);
                }
            }
        });
        return Ok(RunningBackend {
            child: BackendChild::Sidecar(child),
            terminated,
        });
    }

    #[cfg(all(not(target_os = "macos"), not(target_os = "windows")))]
    {
        let mut command = backend_command()?;
        configure_standard_command(&mut command, port, runtime_dir);
        let child = command
            .spawn()
            .map_err(|_| io_error("Failed to start UsSeus backend"))?;
        Ok(RunningBackend {
            child: BackendChild::Standard(child),
            terminated: Arc::new(AtomicBool::new(false)),
        })
    }
}

fn development_override_command() -> Option<Command> {
    env::var_os("USSEUS_BACKEND_EXE").map(Command::new)
}

fn configure_standard_command(command: &mut Command, port: u16, runtime_dir: &Path) {
    command
        .current_dir(runtime_dir)
        .env("APP_BIND", "127.0.0.1")
        .env("APP_PORT", port.to_string())
        .env("AUTH_ENABLED", "true")
        .env("LOCALHOST_BYPASS", "false")
        .env("SHELL_ENABLED", "false")
        .env("ODYSSEUS_DISABLE_MCP", "true")
        .env("ODYSSEUS_DATA_DIR", runtime_dir)
        .env("USSEUS_NATIVE_SHELL", "1");

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000);
    }
}

#[cfg(all(not(target_os = "macos"), not(target_os = "windows")))]
fn backend_command() -> NativeResult<Command> {
    for candidate in adjacent_backend_candidates() {
        if candidate.exists() {
            return Ok(Command::new(candidate));
        }
    }

    let script = find_dev_backend_script()
        .ok_or_else(|| io_error("native_backend.py was not found for development startup"))?;

    let mut command = if cfg!(windows) {
        let mut py = Command::new("py");
        py.arg("-3");
        py
    } else {
        Command::new("python3")
    };
    command.arg(script);
    Ok(command)
}

#[cfg(all(not(target_os = "macos"), not(target_os = "windows")))]
fn adjacent_backend_candidates() -> Vec<PathBuf> {
    let mut candidates = Vec::new();
    if let Ok(current_exe) = env::current_exe() {
        if let Some(dir) = current_exe.parent() {
            candidates.push(dir.join("UsSeusBackend.exe"));
            candidates.push(dir.join("UsSeusBackend"));
            candidates.push(dir.join("usseus-backend.exe"));
            candidates.push(dir.join("usseus-backend"));
        }
    }
    candidates
}

#[cfg(all(not(target_os = "macos"), not(target_os = "windows")))]
fn find_dev_backend_script() -> Option<PathBuf> {
    let candidates = [
        Path::new("native_backend.py").to_path_buf(),
        Path::new("../native_backend.py").to_path_buf(),
        Path::new("../../native_backend.py").to_path_buf(),
    ];
    candidates.into_iter().find(|path| path.exists())
}

fn wait_for_backend(backend: &mut RunningBackend, port: u16, timeout: Duration) -> bool {
    let start = Instant::now();
    while start.elapsed() < timeout {
        if health_check(port) {
            return true;
        }
        if backend.has_exited() {
            return false;
        }
        thread::sleep(Duration::from_millis(500));
    }
    false
}

fn health_check(port: u16) -> bool {
    let address = format!("127.0.0.1:{port}");
    let Ok(mut stream) = TcpStream::connect(address) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));

    let request = b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n";
    if stream.write_all(request).is_err() {
        return false;
    }

    let mut response = String::new();
    stream.read_to_string(&mut response).is_ok() && response.starts_with("HTTP/1.1 200")
}

fn stop_backend(app: &tauri::AppHandle) {
    let state = app.state::<BackendState>();
    if let Ok(mut child_slot) = state.child.lock() {
        if let Some(child) = child_slot.take() {
            stop_child(child);
        }
    };
    if let Ok(mut port) = state.port.lock() {
        *port = None;
    };
}

fn stop_child(child: BackendChild) {
    match child {
        BackendChild::Standard(mut child) => {
            let _ = child.kill();
            let _ = child.wait();
        }
        BackendChild::Sidecar(child) => {
            let _ = child.kill();
        }
    }
}
