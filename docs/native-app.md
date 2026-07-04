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
```

`APP_PORT` defaults to `7000`. The Tauri shell probes `7000-7010` and passes the
selected loopback port to the backend process.

## Windows development flow

Backend sidecar prototype:

```powershell
py -3 -m PyInstaller --noconfirm --clean UsSeusBackend.spec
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
