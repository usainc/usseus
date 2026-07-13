#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::{
    env,
    io::{Read, Write},
    net::{TcpListener, TcpStream},
    path::{Path, PathBuf},
    process::{Child, Command},
    sync::Mutex,
    thread,
    time::{Duration, Instant},
};

use tauri::{Manager, WebviewUrl, WebviewWindowBuilder, WindowEvent};

const DEFAULT_PORT: u16 = 7000;
const MAX_FALLBACK_PORT: u16 = 7010;
const STARTUP_TIMEOUT: Duration = Duration::from_secs(60);
type NativeResult<T> = Result<T, Box<dyn std::error::Error>>;

struct BackendState {
    child: Mutex<Option<Child>>,
    port: Mutex<Option<u16>>,
}

fn main() {
    tauri::Builder::default()
        .manage(BackendState {
            child: Mutex::new(None),
            port: Mutex::new(None),
        })
        .setup(|app| {
            let port = choose_loopback_port()
                .ok_or_else(|| io_error("No available loopback port in 7000-7010"))?;

            let child = start_backend(port)?;
            let ready = wait_for_backend(port, STARTUP_TIMEOUT);
            if ready {
                let url = format!("http://127.0.0.1:{port}/");
                let parsed_url = url::Url::parse(&url)?;
                WebviewWindowBuilder::new(
                    app,
                    "main",
                    WebviewUrl::External(parsed_url),
                )
                .title("UsSeus")
                .inner_size(1280.0, 860.0)
                .min_inner_size(960.0, 640.0)
                .build()?;
            } else {
                stop_child(child);
                WebviewWindowBuilder::new(
                    app,
                    "startup-error",
                    WebviewUrl::App("startup-error.html".into()),
                )
                .title("UsSeus")
                .inner_size(640.0, 460.0)
                .build()?;
                return Ok(());
            }

            let state = app.state::<BackendState>();
            *state.child.lock().map_err(|_| io_error("Backend state lock poisoned"))? = Some(child);
            *state.port.lock().map_err(|_| io_error("Backend port lock poisoned"))? = Some(port);
            Ok(())
        })
        .on_window_event(|window, event| {
            if matches!(event, WindowEvent::CloseRequested { .. }) {
                if let Some(state) = window.try_state::<BackendState>() {
                    if let Ok(mut child_slot) = state.child.lock() {
                        if let Some(child) = child_slot.take() {
                            stop_child(child);
                        }
                    }
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("failed to run UsSeus native shell");
}

fn io_error(message: &str) -> std::io::Error {
    std::io::Error::new(std::io::ErrorKind::Other, message)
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

fn start_backend(port: u16) -> NativeResult<Child> {
    let mut command = backend_command()?;
    command
        .env("APP_BIND", "127.0.0.1")
        .env("APP_PORT", port.to_string())
        .env("AUTH_ENABLED", "true")
        .env("LOCALHOST_BYPASS", "false")
        .env("SHELL_ENABLED", "false")
        .env("ODYSSEUS_DISABLE_MCP", "true")
        .env("USSEUS_NATIVE_SHELL", "1");

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000);
    }

    command
        .spawn()
        .map_err(|err| io_error(&format!("Failed to start UsSeus backend: {err}")).into())
}

fn backend_command() -> NativeResult<Command> {
    if let Ok(path) = env::var("USSEUS_BACKEND_EXE") {
        return Ok(Command::new(path));
    }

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

fn find_dev_backend_script() -> Option<PathBuf> {
    let candidates = [
        Path::new("native_backend.py").to_path_buf(),
        Path::new("../native_backend.py").to_path_buf(),
        Path::new("../../native_backend.py").to_path_buf(),
    ];
    candidates.into_iter().find(|path| path.exists())
}

fn wait_for_backend(port: u16, timeout: Duration) -> bool {
    let start = Instant::now();
    while start.elapsed() < timeout {
        if health_check(port) {
            return true;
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

fn stop_child(mut child: Child) {
    let _ = child.kill();
    let _ = child.wait();
}
