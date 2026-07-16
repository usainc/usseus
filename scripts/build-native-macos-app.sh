#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUSTC="${RUSTC:-$(command -v rustc || true)}"
NPX="${NPX:-$(command -v npx || true)}"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "The native macOS bundle must be built on macOS." >&2
  exit 1
fi

if [[ "$(uname -m)" != "arm64" ]]; then
  echo "The current macOS beta build supports Apple Silicon (arm64) only." >&2
  exit 1
fi

if [[ -z "$RUSTC" || ! -x "$RUSTC" ]]; then
  echo "rustc was not found. Install or select the Rust toolchain first." >&2
  exit 1
fi

if [[ -z "$NPX" || ! -x "$NPX" ]]; then
  echo "npx was not found. Install Node.js before building the native app." >&2
  exit 1
fi

TARGET_TRIPLE="$($RUSTC --print host-tuple)"
if [[ "$TARGET_TRIPLE" != "aarch64-apple-darwin" ]]; then
  echo "Expected Rust target aarch64-apple-darwin, got $TARGET_TRIPLE." >&2
  exit 1
fi

LAUNCHER="$ROOT/src-tauri/binaries/UsSeusBackend-$TARGET_TRIPLE"
RUNTIME="$ROOT/src-tauri/binaries/UsSeusBackendRuntime"
if [[ ! -x "$LAUNCHER" ]]; then
  echo "Staged macOS sidecar launcher is missing or not executable: $LAUNCHER" >&2
  echo "Run scripts/build-native-macos-sidecar.sh first." >&2
  exit 1
fi

if [[ ! -x "$RUNTIME/UsSeusBackend" || ! -d "$RUNTIME/UsSeusBackend._internal" ]]; then
  echo "Staged macOS sidecar runtime is incomplete: $RUNTIME" >&2
  echo "Run scripts/build-native-macos-sidecar.sh first." >&2
  exit 1
fi

cd "$ROOT"
"$NPX" --yes @tauri-apps/cli@2.11.4 build --config src-tauri/tauri.macos.conf.json
