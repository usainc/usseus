import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_macos_bundle_config_is_explicit_and_platform_isolated():
    mac = json.loads(
        (ROOT / "src-tauri" / "tauri.macos.conf.json").read_text(encoding="utf-8")
    )
    bundle = mac["bundle"]

    assert mac["identifier"] == "com.usainc.usseus"
    assert bundle["targets"] == ["app", "dmg"]
    assert bundle["externalBin"] == ["binaries/UsSeusBackend"]
    assert bundle["macOS"]["signingIdentity"] == "-"
    assert bundle["macOS"]["files"]["Resources/UsSeusBackendRuntime"] == (
        "binaries/UsSeusBackendRuntime"
    )
    assert "binaries/_internal" not in json.dumps(mac)


def test_canonical_macos_build_script_validates_staging_and_uses_pinned_config():
    script = (ROOT / "scripts" / "build-native-macos-app.sh").read_text(
        encoding="utf-8"
    )

    assert '"$(uname -s)" != "Darwin"' in script
    assert '"$(uname -m)" != "arm64"' in script
    assert 'aarch64-apple-darwin' in script
    assert 'UsSeusBackend-$TARGET_TRIPLE' in script
    assert '$RUNTIME/UsSeusBackend' in script
    assert '$RUNTIME/UsSeusBackend._internal' in script
    assert '@tauri-apps/cli@2.11.4 build --config src-tauri/tauri.macos.conf.json' in script
    assert 'requirements-optional' not in script
    assert 'git clean' not in script


def test_native_app_docs_use_only_the_canonical_macos_wrapper():
    docs = (ROOT / "docs" / "native-app.md").read_text(encoding="utf-8")

    assert "./scripts/build-native-macos-app.sh" in docs
    assert (
        "npx --yes @tauri-apps/cli@2 build --config src-tauri/tauri.conf.json"
        not in docs
    )
    assert "automatically merges `src-tauri/tauri.macos.conf.json`" not in docs


def test_windows_runtime_mapping_and_generated_payload_ignore_remain_intact():
    base = json.loads(
        (ROOT / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8")
    )
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")

    assert base["bundle"]["externalBin"] == ["binaries/UsSeusBackend"]
    assert base["bundle"]["resources"]["binaries/_internal"] == "_internal"
    assert "src-tauri/binaries/" in ignore


def test_native_backend_keeps_secure_macos_defaults():
    source = (ROOT / "native_backend.py").read_text(encoding="utf-8")

    assert 'os.environ["APP_BIND"] = "127.0.0.1"' in source
    assert 'os.environ["AUTH_ENABLED"] = "true"' in source
    assert 'os.environ["LOCALHOST_BYPASS"] = "false"' in source
    assert 'os.environ["SHELL_ENABLED"] = "false"' in source
    assert 'os.environ["ODYSSEUS_DISABLE_MCP"] = "true"' in source
