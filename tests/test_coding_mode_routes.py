from fastapi import FastAPI
from fastapi.testclient import TestClient

from routes.coding_mode_routes import setup_coding_mode_routes
from routes.shell_routes import setup_shell_routes


def _client(monkeypatch, shell_enabled="true"):
    import src.coding_mode as coding_mode

    coding_mode._GRANTS.clear()
    coding_mode._SHELL_GRANTS.clear()
    coding_mode._PREVIEW_TOKENS.clear()
    monkeypatch.setenv("AUTH_ENABLED", "false")
    monkeypatch.setenv("SHELL_ENABLED", shell_enabled)
    app = FastAPI()

    @app.middleware("http")
    async def test_user_middleware(request, call_next):
        user = request.headers.get("x-test-user")
        if user:
            request.state.current_user = user
        return await call_next(request)

    app.include_router(setup_coding_mode_routes())
    app.include_router(setup_shell_routes())
    return TestClient(app)


def _headers(user=None):
    return {"x-test-user": user} if user else None


def _enable(client, workspace, session="test-session-1", user=None):
    return client.post(
        "/api/coding-mode/enable",
        json={
            "confirm": True,
            "coding_mode_session": session,
            "workspace": str(workspace),
        },
        headers=_headers(user),
    )


def _enable_shell(client, workspace, session="test-session-1", user=None):
    return client.post(
        "/api/coding-mode/enable-shell",
        json={
            "confirm": True,
            "coding_mode_session": session,
            "workspace": str(workspace),
        },
        headers=_headers(user),
    )


def _preview(client, workspace, path="hello.txt", content="hello\n", session="test-session-1", user=None):
    return client.post(
        "/api/coding-mode/preview-write",
        json={
            "path": path,
            "content": content,
            "workspace": str(workspace),
            "coding_mode_session": session,
        },
        headers=_headers(user),
    )


def _confirm(
    client,
    workspace,
    path="hello.txt",
    content="hello\n",
    preview_id=None,
    session="test-session-1",
    user=None,
):
    payload = {
        "path": path,
        "content": content,
        "workspace": str(workspace),
        "coding_mode_session": session,
    }
    if preview_id is not None:
        payload["preview_id"] = preview_id
    return client.post("/api/coding-mode/confirm-write", json=payload, headers=_headers(user))


def test_coding_mode_enable_allows_file_routes_when_shell_master_disabled(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="false")
    (tmp_path / "hello.txt").write_text("hello\n", encoding="utf-8")

    res = _enable(client, tmp_path)
    files = client.get(
        "/api/coding-mode/files",
        params={
            "workspace": str(tmp_path),
            "coding_mode_session": "test-session-1",
        },
    )
    read = client.get(
        "/api/coding-mode/file",
        params={
            "path": "hello.txt",
            "workspace": str(tmp_path),
            "coding_mode_session": "test-session-1",
        },
    )

    assert res.status_code == 200
    assert res.json()["server_shell_enabled"] is False
    assert res.json()["coding_mode_enabled"] is True
    assert files.status_code == 200
    assert read.status_code == 200
    assert read.json()["content"] == "hello\n"


def test_shell_exec_requires_session_grant_even_when_shell_master_enabled(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="true")

    res = client.post(
        "/api/shell/exec",
        json={
            "command": "echo should-not-run",
            "coding_mode_session": "missing-grant",
            "workspace": str(tmp_path),
        },
    )

    assert res.status_code == 403
    assert "Coding Mode permission" in res.text


def test_shell_exec_uses_grant_and_mocked_executor(monkeypatch, tmp_path):
    import routes.shell_routes as shell_routes

    client = _client(monkeypatch, shell_enabled="true")

    async def fake_exec(command, timeout=30, cwd=None):
        return {"stdout": f"{command}@{cwd}", "stderr": "", "exit_code": 0}

    monkeypatch.setattr(shell_routes, "_exec_shell", fake_exec)
    assert _enable(client, tmp_path).status_code == 200
    assert _enable_shell(client, tmp_path).status_code == 200

    res = client.post(
        "/api/shell/exec",
        json={
            "command": "echo ok",
            "coding_mode_session": "test-session-1",
            "workspace": str(tmp_path),
        },
    )

    assert res.status_code == 200
    assert res.json()["exit_code"] == 0
    assert str(tmp_path) in res.json()["stdout"]


def test_dangerous_shell_command_is_blocked_after_grant(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="true")
    assert _enable(client, tmp_path).status_code == 200
    assert _enable_shell(client, tmp_path).status_code == 200

    res = client.post(
        "/api/shell/exec",
        json={
            "command": "git push origin dev",
            "coding_mode_session": "test-session-1",
            "workspace": str(tmp_path),
        },
    )

    assert res.status_code == 403
    assert "safety policy" in res.text


def test_shell_exec_rejects_when_shell_master_disabled_even_with_coding_grant(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="false")
    assert _enable(client, tmp_path).status_code == 200

    res = client.post(
        "/api/shell/exec",
        json={
            "command": "echo should-not-run",
            "coding_mode_session": "test-session-1",
            "workspace": str(tmp_path),
        },
    )

    assert res.status_code == 403
    assert "Shell access is disabled" in res.text


def test_shell_exec_requires_explicit_shell_grant(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="true")
    assert _enable(client, tmp_path).status_code == 200

    res = client.post(
        "/api/shell/exec",
        json={
            "command": "echo should-not-run",
            "coding_mode_session": "test-session-1",
            "workspace": str(tmp_path),
        },
    )

    assert res.status_code == 403
    assert "Shell permission" in res.text


def test_workspace_write_preview_rejects_path_traversal(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="true")
    assert _enable(client, tmp_path).status_code == 200

    res = client.post(
        "/api/coding-mode/preview-write",
        json={
            "path": "../escape.txt",
            "content": "x",
            "workspace": str(tmp_path),
            "coding_mode_session": "test-session-1",
        },
    )

    assert res.status_code == 403


def test_workspace_write_and_read_reject_env_files(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="true")
    (tmp_path / ".env").write_text("OPENAI_API_KEY=placeholder", encoding="utf-8")
    assert _enable(client, tmp_path).status_code == 200

    write_res = client.post(
        "/api/coding-mode/preview-write",
        json={
            "path": ".env",
            "content": "x",
            "workspace": str(tmp_path),
            "coding_mode_session": "test-session-1",
        },
    )
    read_res = client.get(
        "/api/coding-mode/file",
        params={
            "path": ".env",
            "workspace": str(tmp_path),
            "coding_mode_session": "test-session-1",
        },
    )
    confirm_res = _confirm(client, tmp_path, path=".env", content="x", preview_id="not-used")

    assert write_res.status_code == 403
    assert read_res.status_code == 403
    assert confirm_res.status_code == 403


def test_workspace_write_rejects_absolute_path_outside_workspace(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="true")
    outside = tmp_path.parent / "outside.txt"
    assert _enable(client, tmp_path).status_code == 200

    res = client.post(
        "/api/coding-mode/preview-write",
        json={
            "path": str(outside),
            "content": "x",
            "workspace": str(tmp_path),
            "coding_mode_session": "test-session-1",
        },
    )

    assert res.status_code == 403


def test_confirm_write_without_preview_token_fails(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="false")
    assert _enable(client, tmp_path).status_code == 200

    confirm = _confirm(client, tmp_path)

    assert confirm.status_code == 403
    assert "Preview token" in confirm.text
    assert not (tmp_path / "hello.txt").exists()


def test_confirm_write_with_invalid_preview_token_fails(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="false")
    assert _enable(client, tmp_path).status_code == 200

    confirm = _confirm(client, tmp_path, preview_id="not-a-real-token")

    assert confirm.status_code == 403
    assert "Preview token" in confirm.text
    assert not (tmp_path / "hello.txt").exists()


def test_confirm_write_with_preview_token_for_another_session_fails(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="false")
    assert _enable(client, tmp_path, session="session-one").status_code == 200
    assert _enable(client, tmp_path, session="session-two").status_code == 200
    preview = _preview(client, tmp_path, session="session-one")

    confirm = _confirm(client, tmp_path, preview_id=preview.json()["preview_id"], session="session-two")

    assert confirm.status_code == 403
    assert "does not match" in confirm.text
    assert not (tmp_path / "hello.txt").exists()


def test_confirm_write_with_preview_token_for_another_user_fails(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="false")
    assert _enable(client, tmp_path, user="alice").status_code == 200
    assert _enable(client, tmp_path, user="bob").status_code == 200
    preview = _preview(client, tmp_path, user="alice")

    confirm = _confirm(client, tmp_path, preview_id=preview.json()["preview_id"], user="bob")

    assert confirm.status_code == 403
    assert "does not match" in confirm.text
    assert not (tmp_path / "hello.txt").exists()


def test_confirm_write_with_preview_token_for_another_path_fails(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="false")
    assert _enable(client, tmp_path).status_code == 200
    preview = _preview(client, tmp_path, path="a.txt", content="hello\n")

    confirm = _confirm(
        client,
        tmp_path,
        path="b.txt",
        content="hello\n",
        preview_id=preview.json()["preview_id"],
    )

    assert confirm.status_code == 403
    assert "does not match" in confirm.text
    assert not (tmp_path / "b.txt").exists()


def test_confirm_write_with_preview_token_for_another_workspace_fails(monkeypatch, tmp_path):
    workspace_a = tmp_path / "workspace-a"
    workspace_b = tmp_path / "workspace-b"
    workspace_a.mkdir()
    workspace_b.mkdir()
    client = _client(monkeypatch, shell_enabled="false")
    assert _enable(client, workspace_a).status_code == 200
    preview = _preview(client, workspace_a, path="hello.txt", content="hello\n")

    confirm = _confirm(
        client,
        workspace_b,
        path="hello.txt",
        content="hello\n",
        preview_id=preview.json()["preview_id"],
    )

    assert confirm.status_code == 403
    assert "does not match" in confirm.text
    assert not (workspace_b / "hello.txt").exists()


def test_confirm_write_with_changed_content_after_preview_fails(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="false")
    assert _enable(client, tmp_path).status_code == 200
    preview = _preview(client, tmp_path, content="hello\n")

    confirm = _confirm(client, tmp_path, content="changed\n", preview_id=preview.json()["preview_id"])

    assert confirm.status_code == 403
    assert "does not match" in confirm.text
    assert not (tmp_path / "hello.txt").exists()


def test_confirm_write_with_expired_preview_token_fails(monkeypatch, tmp_path):
    import src.coding_mode as coding_mode

    client = _client(monkeypatch, shell_enabled="false")
    assert _enable(client, tmp_path).status_code == 200
    preview = _preview(client, tmp_path)
    coding_mode._PREVIEW_TOKENS[preview.json()["preview_id"]]["expires_at"] = 0

    confirm = _confirm(client, tmp_path, preview_id=preview.json()["preview_id"])

    assert confirm.status_code == 403
    assert "Preview token" in confirm.text
    assert not (tmp_path / "hello.txt").exists()


def test_preview_then_confirm_write_inside_workspace(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="true")
    assert _enable(client, tmp_path).status_code == 200

    preview = _preview(client, tmp_path)
    confirm = _confirm(client, tmp_path, preview_id=preview.json()["preview_id"])

    assert preview.status_code == 200
    assert "+hello" in preview.json()["diff"]
    assert confirm.status_code == 200
    assert (tmp_path / "hello.txt").read_text(encoding="utf-8") == "hello\n"


def test_preview_token_cannot_be_reused_after_successful_confirm(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="false")
    assert _enable(client, tmp_path).status_code == 200
    preview = _preview(client, tmp_path)
    token = preview.json()["preview_id"]

    first = _confirm(client, tmp_path, preview_id=token)
    second = _confirm(client, tmp_path, preview_id=token)

    assert first.status_code == 200
    assert second.status_code == 403
    assert "Preview token" in second.text


def test_preview_then_confirm_write_inside_workspace_when_shell_master_disabled(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="false")
    assert _enable(client, tmp_path).status_code == 200

    preview = _preview(client, tmp_path)
    confirm = _confirm(client, tmp_path, preview_id=preview.json()["preview_id"])

    assert preview.status_code == 200
    assert confirm.status_code == 200
    assert (tmp_path / "hello.txt").read_text(encoding="utf-8") == "hello\n"


def test_disable_revokes_shell_and_file_write(monkeypatch, tmp_path):
    client = _client(monkeypatch, shell_enabled="true")
    assert _enable(client, tmp_path).status_code == 200
    assert _enable_shell(client, tmp_path).status_code == 200
    preview = _preview(client, tmp_path)
    assert client.post(
        "/api/coding-mode/disable",
        json={"coding_mode_session": "test-session-1"},
    ).status_code == 200

    shell_res = client.post(
        "/api/shell/exec",
        json={
            "command": "echo should-not-run",
            "coding_mode_session": "test-session-1",
            "workspace": str(tmp_path),
        },
    )
    write_res = client.post(
        "/api/coding-mode/confirm-write",
        json={
            "path": "hello.txt",
            "content": "x",
            "preview_id": preview.json()["preview_id"],
            "workspace": str(tmp_path),
            "coding_mode_session": "test-session-1",
        },
    )

    assert shell_res.status_code == 403
    assert write_res.status_code == 403
