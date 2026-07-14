from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_shared_native_ui_copy_is_platform_neutral():
    login = (ROOT / "static" / "login.html").read_text(encoding="utf-8")
    startup = (ROOT / "native-ui" / "startup.html").read_text(encoding="utf-8")
    startup_error = (ROOT / "native-ui" / "startup-error.html").read_text(
        encoding="utf-8"
    )

    assert "Bu Mac" not in login
    assert "Bu Mac" not in startup
    assert "Bu cihaz için güvenli admin hesabınızı oluşturun." in login
    assert "`macOS:" not in startup_error
    assert "`İşletim sistemi:" in startup_error
