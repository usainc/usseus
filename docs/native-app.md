# UsSeus Native App Prototype

This is an experimental Windows-first native shell plan for UsSeus. It keeps the
existing browser-based launcher intact and adds a separate native path.

## Architecture

- Tauri owns the native desktop window.
- A Python/FastAPI backend runs as a child process.
- The backend binds only to `127.0.0.1`.
- The native shell waits for `/api/health` before opening the UsSeus UI.
- Closing the native window terminates the backend child process.

## Safe defaults

The native backend path forces these defaults before importing the FastAPI app:

```text
APP_BIND=127.0.0.1
AUTH_ENABLED=true
LOCALHOST_BYPASS=false
SHELL_ENABLED=false
ODYSSEUS_DISABLE_MCP=true
```

`APP_PORT` defaults to `7000`. The Tauri shell probes `7000-7010` and passes the
selected loopback port to the backend process.

## Windows development flow

Build the backend sidecar from an isolated Python 3.11 virtual environment. Do
not use a global Conda or system environment for this step, because optional
GUI/ML packages can make PyInstaller discovery non-deterministic.

```powershell
py -3.11 -m venv .venv-native-build
.\.venv-native-build\Scripts\python.exe -m pip install --upgrade pip setuptools wheel
.\.venv-native-build\Scripts\python.exe -m pip install -r requirements.txt pyinstaller
.\.venv-native-build\Scripts\python.exe -m PyInstaller --noconfirm --clean UsSeusBackend.spec
```

The first native sidecar milestone intentionally installs `requirements.txt`
only. Do not install `requirements-optional.txt` unless a later packaging task
explicitly validates those optional features.

Expected sidecar output:

```text
dist\UsSeusBackend\UsSeusBackend.exe
```

Tauri development can also run against the Python source entrypoint. From the
repository root, start the Tauri shell with the Rust/Tauri toolchain installed:

```powershell
cargo tauri dev --config src-tauri/tauri.conf.json
```

If a packaged backend sidecar is available, point the shell at it explicitly:

```powershell
$env:USSEUS_BACKEND_EXE = "F:\LocalOdysseus\dist\UsSeusBackend\UsSeusBackend.exe"
cargo tauri dev --config src-tauri/tauri.conf.json
```

For a packaged native shell, place `UsSeusBackend.exe` next to the Tauri app
executable or set `USSEUS_BACKEND_EXE` during development. The shell also keeps
the source fallback to `native_backend.py` for local prototype work.

The Rust toolchain and Tauri CLI are required for full native shell dev/build
smoke. A successful backend sidecar build alone proves only the Python backend
packaging path.

## Packaging boundaries

Do not include local runtime state in native build outputs:

- `.env`
- `data/`
- `logs/`
- `*.db`
- `*.key`
- `*.pem`
- token or secret files

The existing `UsSeusBackend.spec` includes static assets, scripts, bundled MCP
server sources, non-secret config files, and `.env.example` only.

## Security notes

The native shell does not enable Shell. Shell still requires:

1. Backend started with `SHELL_ENABLED=true`.
2. A valid Coding Mode session grant.
3. An explicit session-level Shell grant from the UI.

Coding Mode file writes still require a backend preview token before
`confirm-write`.

The native prototype disables built-in MCP stdio startup by default. This keeps
the frozen backend sidecar from relaunching itself as a Python interpreter for
bundled MCP scripts; MCP integration can be revisited as a separate packaging
task.
