#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="$(/opt/homebrew/bin/brew --prefix python@3.12)/bin/python3.12"
VENV="$ROOT/.venv-native-macos-build"
DIST="$ROOT/dist/native-macos-sidecar"
WORK="$ROOT/build/native-macos-sidecar"
RUSTC="${RUSTC:-rustc}"
export PYINSTALLER_CONFIG_DIR="${PYINSTALLER_CONFIG_DIR:-$ROOT/build/pyinstaller-config}"
export COPYFILE_DISABLE=1

if [[ ! -x "$PYTHON" ]]; then
  echo "Homebrew Python 3.12 was not found at $PYTHON" >&2
  exit 1
fi

TARGET_TRIPLE="$($RUSTC --print host-tuple)"
if [[ -z "$TARGET_TRIPLE" ]]; then
  echo "rustc did not return a host target triple" >&2
  exit 1
fi

if [[ ! -x "$VENV/bin/python" ]]; then
  "$PYTHON" -m venv "$VENV"
fi

"$VENV/bin/python" -m pip install -r "$ROOT/requirements.txt" pyinstaller
rm -rf "$WORK" "$DIST" "$PYINSTALLER_CONFIG_DIR"
"$VENV/bin/python" -m PyInstaller \
  --noconfirm \
  --clean \
  --distpath "$DIST" \
  --workpath "$WORK" \
  "$ROOT/UsSeusBackend.macos.spec"

SOURCE_DIR="$DIST/UsSeusBackend"
SOURCE="$SOURCE_DIR/UsSeusBackend"
SOURCE_INTERNAL="$SOURCE_DIR/UsSeusBackend._internal"
DEST_DIR="$ROOT/src-tauri/binaries"
DEST="$DEST_DIR/UsSeusBackend-$TARGET_TRIPLE"
DEST_RUNTIME="$DEST_DIR/UsSeusBackendRuntime"

if [[ ! -x "$SOURCE" || ! -d "$SOURCE_INTERNAL" ]]; then
  echo "PyInstaller did not produce the expected onedir sidecar: $SOURCE_DIR" >&2
  exit 1
fi

mkdir -p "$DEST_DIR"
"${CLANG:-/usr/bin/clang}" \
  -Os \
  -Wall \
  -Wextra \
  -o "$DEST" \
  "$ROOT/src-tauri/sidecar/usseus-backend-launcher.c"
codesign --force --sign - --timestamp=none "$DEST"
rm -rf "$DEST_RUNTIME"
COPYFILE_DISABLE=1 /usr/bin/ditto "$SOURCE_DIR" "$DEST_RUNTIME"
find "$DEST_RUNTIME" -type f -name '._*' -delete

echo "macOS sidecar: $SOURCE"
echo "Runtime payload: $SOURCE_INTERNAL"
echo "Tauri launcher staging: $DEST"
echo "Tauri runtime staging: $DEST_RUNTIME"
