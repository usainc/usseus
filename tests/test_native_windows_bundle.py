import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_windows_tauri_bundle_declares_named_sidecar_and_runtime():
    config = json.loads((ROOT / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    bundle = config["bundle"]

    assert bundle["externalBin"] == ["binaries/UsSeusBackend"]
    assert bundle["resources"]["binaries/_internal"] == "_internal"


def test_windows_sidecar_staging_script_preserves_safe_boundaries():
    script = (ROOT / "scripts" / "stage-native-windows-sidecar.ps1").read_text(encoding="utf-8")

    assert "rustc -Vv" not in script  # The executable is configurable; -Vv remains explicit.
    assert "-Vv" in script
    assert "UsSeusBackend-$targetTriple.exe" in script
    assert "requirements-optional" not in script
    assert "git clean" not in script


def test_windowed_backend_avoids_console_logging_and_keeps_safe_defaults():
    source = (ROOT / "native_backend.py").read_text(encoding="utf-8")

    assert 'os.environ["APP_BIND"] = "127.0.0.1"' in source
    assert 'os.environ["AUTH_ENABLED"] = "true"' in source
    assert 'os.environ["LOCALHOST_BYPASS"] = "false"' in source
    assert 'os.environ["SHELL_ENABLED"] = "false"' in source
    assert 'os.environ["ODYSSEUS_DISABLE_MCP"] = "true"' in source
    assert "log_config=None" in source


def test_windows_retry_and_duplicate_launch_keep_one_backend_lifecycle():
    source = (ROOT / "src-tauri" / "src" / "main.rs").read_text(encoding="utf-8")

    assert ".plugin(tauri_plugin_single_instance::init" in source
    assert "focus_existing_non_macos_window(app)" in source
    assert ".compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)" in source
    assert 'error_window.hide()' in source
    assert "WindowEvent::CloseRequested { .. } | WindowEvent::Destroyed" not in source
