from pathlib import Path
import subprocess


REPO = Path(__file__).resolve().parents[1]


def test_shared_session_rename_dom_contract():
    result = subprocess.run(
        ["node", "--test", "tests/session_rename_dom.test.mjs"],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_all_visible_rename_entries_use_the_shared_flow():
    app = (REPO / "static" / "app.js").read_text(encoding="utf-8")
    sessions = (REPO / "static" / "js" / "sessions.js").read_text(encoding="utf-8")
    index = (REPO / "static" / "index.html").read_text(encoding="utf-8")

    assert "sessionModule.startSessionRename({" in app
    assert sessions.count("startSessionRename({") == 3
    assert "openSessionRenameEditor({" in sessions
    rename_block = app[
        app.index("// Rename session from top bar"):
        app.index("// Custom preset modal handlers")
    ]
    assert "document.createElement('input')" not in rename_block
    assert "rename-session-modal" not in index
    assert "rename-session-option" not in index
