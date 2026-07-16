# UsSeus Native App

The Tauri shell is a separate native path that keeps the existing browser-based
launchers intact. Windows and macOS use platform-specific packaging inputs so a
change to one platform does not replace the other platform's sidecar build.

## Architecture

- Tauri owns the native desktop window.
- A Python/FastAPI backend runs as a child process.
- The backend binds only to `127.0.0.1`.
- The macOS shell shows a local branded startup window immediately and keeps
  the main UsSeus UI hidden until `/api/health` succeeds.
- Closing the main or startup window terminates the backend child process and
  quits the app. This deliberately simple close policy prevents a hidden local
  service from remaining active with no visible application.
- The native app is single-instance on macOS, so an accidental second launch
  focuses the existing window instead of starting another backend.

## Safe defaults

The native backend path forces these defaults before importing the FastAPI app:

```text
APP_BIND=127.0.0.1
AUTH_ENABLED=true
LOCALHOST_BYPASS=false
SHELL_ENABLED=false
ODYSSEUS_DISABLE_MCP=true
```

`APP_PORT` defaults to `7001`. The macOS Tauri shell probes `7001-7099` and
passes the selected loopback port to both the backend and WebView. Port `7000`
is intentionally avoided because it is reserved for ControlCe.

## macOS native beta flow

The native macOS beta is self-contained at runtime. It does not use the legacy
`build-macos-app.sh` wrapper, a repository virtual environment, Homebrew Python,
Terminal PATH, or a backend path supplied through `USSEUS_BACKEND_EXE`.

Build the self-contained backend sidecar with Homebrew Python 3.12:

```bash
RUSTC=/path/to/rustc ./scripts/build-native-macos-sidecar.sh
```

The script creates the ignored `.venv-native-macos-build/` environment and
installs only `requirements.txt` plus PyInstaller. It does not install
`requirements-optional.txt`. It derives the host triple from
`rustc --print host-tuple`, builds an onedir runtime, and stages its executable
as:

```text
src-tauri/binaries/UsSeusBackend-$TARGET_TRIPLE
```

The ignored `src-tauri/binaries/UsSeusBackendRuntime/` payload is copied into
`Contents/Resources` with `bundle.macOS.files`. The target-suffixed Tauri
sidecar is a minimal native launcher built from
`src-tauri/sidecar/usseus-backend-launcher.c`; it calls `execv` on the
PyInstaller onedir executable inside that Resources payload. `execv` preserves
the PID, so the Tauri-owned sidecar becomes the serving backend instead of
creating a wrapper or bootloader child. This avoids the permanent parent
process used by PyInstaller one-file mode while remaining runtime-independent
from Homebrew Python, virtual environments, Terminal PATH, and the repo.

Build the Tauri app and DMG from the repository root with the canonical macOS
wrapper after the sidecar staging step succeeds:

```bash
./scripts/build-native-macos-app.sh
```

The wrapper validates macOS, Apple Silicon, the Rust target, and both staged
sidecar components before invoking the pinned Tauri CLI with
`src-tauri/tauri.macos.conf.json` explicitly. This avoids relying on implicit
platform-config merging and prevents the Windows-only `binaries/_internal`
resource mapping from leaking into a macOS bundle. The macOS config sets the
`com.usainc.usseus` identifier, embeds `binaries/UsSeusBackend` and its
PyInstaller runtime payload, limits the bundle targets to `app` and `dmg`, and
uses the ad-hoc signing identity `-`.
The capability file grants only `shell:allow-spawn` for that named sidecar; it
does not allow arbitrary shell commands.

At launch, Tauri creates its application data directory (normally
`~/Library/Application Support/com.usainc.usseus`), sets that directory as the
backend working directory, and passes it through the existing single data-root
mechanism `ODYSSEUS_DATA_DIR`. Databases, auth state, sessions, uploads, caches,
and logs therefore stay outside the app bundle and source checkout. The app
shows a repository-owned UsSeus loading screen while it starts the backend and
waits for `GET /api/health`. The main WebView remains hidden until its first
page load finishes. Startup has a bounded timeout and never renders a raw
backend error, localhost URL, environment value, or source path.

### Daily-use macOS behavior

Native-Mac-1B uses marketing version `0.1.0-beta.2`, bundle version `2`, bundle
identifier `com.usainc.usseus`, and the existing approved UsSeus mark. The
1024-pixel icon input is a mechanical rasterization of the tracked UsSeus SVG,
not new artwork.

The macOS menu bar provides About, Settings, native editing roles, reload,
zoom, full screen, standard window actions, approved project/help links, and a
restrained diagnostics screen. About includes the AGPL-3.0-or-later license and
"Based on Odysseus" attribution. Settings invokes the existing settings action
in the authenticated main UI; it does nothing while that action is unavailable
on the login screen.

The local service is monitored every three seconds. A terminated sidecar is
treated as unavailable on the next monitor pass; otherwise three consecutive
failed health checks are required before the UI enters recovery. Recovery does
not restart automatically: it hides the main window and offers Retry or Quit.
Retry stops any retained child, selects a safe loopback port again, and performs
one bounded startup attempt. This avoids both duplicate services and an
infinite restart loop.

The diagnostics window and Copy Diagnostics action contain only the app
version, macOS version, architecture, selected local port, health state, the
fixed native-MCP-disabled state, and an allowlisted error code. Runtime paths,
auth configuration, process environments, document contents, and secrets are
not included.

Closing the main window quits the application and local service. Cmd+Q does the
same. A second launch focuses the visible existing window without starting a
second backend. After a full quit, launching from the Dock or Finder starts one
new app and one new backend. Keeping the backend alive with no visible window
is intentionally not supported in this beta.

Ad-hoc signing is used for local beta verification. The beta is Apple Silicon
only and is not notarized; production Developer ID signing, notarization, and
Intel validation remain future work. Native MCP packaging remains disabled.

`USSEUS_BACKEND_EXE` remains an explicit developer/debug override. A packaged
macOS build never needs it and normally starts the Tauri sidecar by name.

### macOS PyInstaller contents and exclusions

`UsSeusBackend.macos.spec` includes tracked static UI assets, operational
scripts used by core/Coding Mode features, hardware-fit model metadata,
non-secret configuration, the AGPL license, and acknowledgments. It does not
bundle `.env` files, repository `data/`, logs, databases, uploads, secrets, or
the `mcp_servers/` source tree. Built-in native MCP startup remains disabled
with `ODYSSEUS_DISABLE_MCP=true`.

The spec excludes only packages outside the required beta surface:

- PyQt, PySide, QtPy, Tk, and Matplotlib: unused GUI stacks; Tauri owns the UI.
- Torch, TorchVision, TorchAudio, TensorFlow, Diffusers, and SciPy: optional ML
  stacks not used by core provider HTTP calls or local-model discovery.
- Pandas, PyArrow, Dask, Tables, and OpenPyXL: optional data-analysis stacks.
- IPython, nbformat, Black, Sphinx, pytest, and PyInstaller: development,
  notebook, test, documentation, and build-only tooling.
- boto3 and botocore: optional cloud SDKs not used by the native beta.

Core FastAPI/auth/chat/provider/Coding Mode/workspace/settings packages remain
included, as do NumPy, FastEmbed/ONNX, Chroma's HTTP client, HTTP clients,
cryptography, and the installed MCP Python dependency required by imports. The
native milestone disables bundled MCP process startup rather than deleting core
modules that the application imports.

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

Stage the PyInstaller onedir executable and runtime for Tauri after the build:

```powershell
.\scripts\stage-native-windows-sidecar.ps1
```

The staging script derives the active Windows host triple from `rustc -Vv`.
It copies the executable to the target-suffixed, ignored Tauri sidecar path and
copies PyInstaller's ignored `_internal` directory as a Tauri bundle resource.
The packaged app therefore does not need the repository, `dist`, Python, a
virtual environment, or `USSEUS_BACKEND_EXE`.

From the repository root, start the Tauri shell with the staged sidecar and the
Rust/Tauri toolchain installed:

```powershell
cargo tauri dev --config src-tauri/tauri.conf.json
```

If a packaged backend sidecar is available, point the shell at it explicitly:

```powershell
$env:USSEUS_BACKEND_EXE = "F:\LocalOdysseus\dist\UsSeusBackend\UsSeusBackend.exe"
cargo tauri dev --config src-tauri/tauri.conf.json
```

`USSEUS_BACKEND_EXE` remains an explicit developer/debug override. Normal
Windows builds and installed apps use only the named bundled sidecar and its
packaged `_internal` runtime. The existing browser launcher remains separate,
and the macOS-specific Tauri configuration is not replaced.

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

The existing Windows `UsSeusBackend.spec` includes static assets, scripts,
bundled MCP server sources, and non-secret config files. The
macOS spec deliberately has the narrower contents documented above.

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
