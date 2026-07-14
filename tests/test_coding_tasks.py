import json
import os
import stat
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from core.database import Base
from routes.coding_mode_routes import _atomic_apply_batch, _atomic_write, setup_coding_mode_routes
from routes.coding_task_routes import setup_coding_task_routes
from src.coding_tasks import (
    CodingTaskService,
    MAX_AUTOMATIC_CONTINUATIONS,
    MAX_EVENTS_PER_TASK,
    MAX_TRANSIENT_RETRIES,
    assess_provider_events,
    run_bounded_continuations,
    sanitize_payload,
)


@pytest.fixture
def service():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    yield CodingTaskService(factory)
    engine.dispose()


def _task(service, workspace, owner="alice", plan=None):
    return service.create_task(
        owner=owner,
        session_id="chat-session-001",
        coding_mode_session="coding-session-001",
        workspace_root=str(workspace),
        objective="Safely update the sample workspace",
        provider="test-provider",
        model="test-model",
        plan=plan or ["inspect", "preview", "apply", "validate", "summary"],
    )


@pytest.fixture
def client_env(monkeypatch, tmp_path, service):
    import src.coding_mode as coding_mode
    import src.coding_tasks as coding_tasks

    coding_mode._GRANTS.clear()
    coding_mode._SHELL_GRANTS.clear()
    coding_mode._PREVIEW_TOKENS.clear()
    monkeypatch.setattr(coding_tasks, "_default_service", service)
    monkeypatch.setenv("AUTH_ENABLED", "false")
    monkeypatch.setenv("SHELL_ENABLED", "false")

    app = FastAPI()

    @app.middleware("http")
    async def test_user(request, call_next):
        request.state.current_user = request.headers.get("x-test-user") or "alice"
        return await call_next(request)

    app.include_router(setup_coding_mode_routes())
    app.include_router(setup_coding_task_routes())
    client = TestClient(app)
    yield client, tmp_path, service


def _headers(owner="alice"):
    return {"x-test-user": owner}


def _enable(client, workspace, owner="alice", session="coding-session-001"):
    return client.post(
        "/api/coding-mode/enable",
        headers=_headers(owner),
        json={
            "confirm": True,
            "workspace": str(workspace),
            "coding_mode_session": session,
        },
    )


def _create(client, workspace, owner="alice", session="coding-session-001", plan=None):
    return client.post(
        "/api/coding/tasks",
        headers=_headers(owner),
        json={
            "objective": "Update sample files safely",
            "session_id": "chat-session-001",
            "coding_mode_session": session,
            "workspace": str(workspace),
            "plan": plan,
        },
    )


def test_task_creation_and_owner_scope(client_env):
    client, workspace, _ = client_env
    assert _enable(client, workspace).status_code == 200
    created = _create(client, workspace)
    assert created.status_code == 200
    task_id = created.json()["id"]
    assert client.get(f"/api/coding/tasks/{task_id}", headers=_headers("alice")).status_code == 200
    assert client.get(f"/api/coding/tasks/{task_id}", headers=_headers("bob")).status_code == 404


def test_other_user_cannot_use_task_workspace(client_env):
    client, workspace, _ = client_env
    (workspace / "visible.txt").write_text("hello", encoding="utf-8")
    assert _enable(client, workspace, "alice").status_code == 200
    assert _enable(client, workspace, "bob").status_code == 200
    task_id = _create(client, workspace, "alice").json()["id"]
    response = client.get(
        f"/api/coding/tasks/{task_id}/file",
        headers=_headers("bob"),
        params={"path": "visible.txt", "coding_mode_session": "coding-session-001"},
    )
    assert response.status_code == 404


def test_task_persists_across_service_instance(service, tmp_path):
    created = _task(service, tmp_path)
    restarted = CodingTaskService(service._session_factory)
    loaded = restarted.get_task(created["id"], "alice")
    assert loaded["objective"] == created["objective"]
    assert loaded["workspace_identity"] == created["workspace_identity"]


def test_explicit_completion_is_required(service, tmp_path):
    task = _task(service, tmp_path, plan=["one"])
    task = service.complete_step(task["id"], "alice", "step-1")
    outcome = service.record_provider_outcome(task["id"], "alice", finish_reason="stop")
    assert outcome["status"] == "continuing"
    assert outcome["status"] != "completed"


def test_complete_action_requires_finished_plan(service, tmp_path):
    task = _task(service, tmp_path, plan=["one"])
    with pytest.raises(ValueError, match="pending_steps_remain"):
        service.complete(task["id"], "alice", "done")
    service.complete_step(task["id"], "alice", "step-1")
    service.record_validation(task["id"], "alice", status="passed", summary="unit tests passed")
    completed = service.complete(task["id"], "alice", "Validated and complete")
    assert completed["status"] == "completed"


def test_finish_reason_length_triggers_bounded_continuation(service, tmp_path):
    task = _task(service, tmp_path)
    outcome = service.record_provider_outcome(task["id"], "alice", finish_reason="length")
    assert outcome["status"] == "continuing"
    assert outcome["continuation_count"] == 1


def test_unexpected_eof_triggers_continuation(service, tmp_path):
    task = _task(service, tmp_path)
    outcome = service.record_provider_outcome(task["id"], "alice", stream_closed=True)
    assert outcome["status"] == "continuing"
    assert outcome["last_provider_finish_reason"] == "unexpected_eof"


def test_transport_retries_are_bounded(service, tmp_path):
    task = _task(service, tmp_path)
    for attempt in range(MAX_TRANSIENT_RETRIES):
        outcome = service.record_provider_outcome(task["id"], "alice", transport_error="network_error")
        assert outcome["status"] == "continuing"
        assert outcome["retry_count"] == attempt + 1
    outcome = service.record_provider_outcome(task["id"], "alice", transport_error="network_error")
    assert outcome["status"] == "paused"
    assert outcome["error_code"] == "transport_retry_limit"


def test_continuation_limit_stops_loop(service, tmp_path):
    task = _task(service, tmp_path)
    for _ in range(MAX_AUTOMATIC_CONTINUATIONS):
        outcome = service.record_provider_outcome(task["id"], "alice", finish_reason="length")
        assert outcome["status"] == "continuing"
    outcome = service.record_provider_outcome(task["id"], "alice", finish_reason="length")
    assert outcome["status"] == "paused"
    assert outcome["continuation_count"] == MAX_AUTOMATIC_CONTINUATIONS


def test_waiting_for_confirmation_does_not_continue(service, tmp_path):
    task = _task(service, tmp_path)
    service.mark_preview(
        task["id"],
        "alice",
        {"preview_id": "preview-1", "path": "a.txt", "operation": "create"},
    )
    outcome = service.record_provider_outcome(task["id"], "alice", finish_reason="length")
    assert outcome["status"] == "waiting_for_confirmation"
    assert outcome["continuation_count"] == 0
    assert outcome["last_checkpoint"]["pending_previews"][0]["preview_id"] == "preview-1"


def test_user_cancellation_stops_continuation(service, tmp_path):
    task = _task(service, tmp_path)
    service.cancel(task["id"], "alice")
    outcome = service.record_provider_outcome(task["id"], "alice", finish_reason="length")
    assert outcome["status"] == "cancelled"
    assert outcome["continuation_count"] == 0


def test_successful_tool_operation_is_not_replayed(service, tmp_path):
    task = _task(service, tmp_path)
    first = service.before_tool(task["id"], "alice", tool_name="read_workspace_file", execution_id="call-1")
    assert first["execute"] is True
    service.after_tool(task["id"], "alice", execution_id="call-1", result={"path": "a.txt"})
    replay = service.before_tool(task["id"], "alice", tool_name="read_workspace_file", execution_id="call-1")
    assert replay["execute"] is False
    assert replay["status"] == "succeeded"
    state = service.continuation_state(task["id"], "alice")
    assert state["recent_tool_results"] == [
        {"tool": "read_workspace_file", "status": "succeeded", "result": {"path": "a.txt"}}
    ]


def test_incomplete_tool_json_never_executes(service, tmp_path):
    task = _task(service, tmp_path)
    gate = service.before_tool(
        task["id"], "alice", tool_name="request_file_preview", execution_id="call-2", arguments_complete=False
    )
    assert gate == {"execute": False, "status": "incomplete_arguments", "result": {}}
    assessed = assess_provider_events(
        [{"type": "tool_call", "name": "request_file_preview", "arguments": '{"path":'}]
    )
    assert assessed["incomplete_tool_call"] is True
    assert assessed["explicit_completion"] is False


def test_provider_completion_tool_is_structured():
    assessed = assess_provider_events(
        [{"type": "tool_call", "name": "complete_coding_task", "arguments": '{"summary":"done"}'}]
    )
    assert assessed["explicit_completion"] is True
    assert assessed["completion_summary"] == "done"


@pytest.mark.asyncio
async def test_provider_neutral_runner_automatically_continues(service, tmp_path):
    task = _task(service, tmp_path, plan=["one"])
    calls = {"count": 0}

    async def provider(state):
        calls["count"] += 1
        if calls["count"] == 1:
            yield {"type": "finish", "finish_reason": "length"}
            return
        service.complete_step(task["id"], "alice", "step-1")
        service.record_validation(task["id"], "alice", status="skipped", summary="Shell unavailable")
        yield {
            "type": "tool_call",
            "name": "complete_coding_task",
            "arguments": {"summary": "Completed from checkpoint"},
        }

    outcome = await run_bounded_continuations(service, task["id"], "alice", provider)
    assert calls["count"] == 2
    assert outcome["status"] == "completed"
    assert outcome["continuation_count"] == 1


def test_provider_identifier_drops_credentials_and_query(service, tmp_path):
    task = service.create_task(
        owner="alice",
        session_id="chat-session-001",
        coding_mode_session="coding-session-001",
        workspace_root=str(tmp_path),
        objective="safe task",
        provider="https://user:password@example.test/v1?api_key=secret",
        model="model-1",
    )
    assert task["provider"] == "https://example.test/v1"
    assert "password" not in task["provider"]
    assert "secret" not in task["provider"]


def test_new_file_requires_preview_and_confirmation(client_env):
    client, workspace, _ = client_env
    assert _enable(client, workspace).status_code == 200
    task_id = _create(client, workspace).json()["id"]
    missing = client.post(
        f"/api/coding/tasks/{task_id}/confirm",
        headers=_headers(),
        json={
            "coding_mode_session": "coding-session-001",
            "changes": [{"path": "new.txt", "content": "hello", "preview_id": "missing"}],
        },
    )
    assert missing.status_code == 403
    preview = client.post(
        f"/api/coding/tasks/{task_id}/previews",
        headers=_headers(),
        json={"path": "new.txt", "content": "hello", "coding_mode_session": "coding-session-001"},
    )
    assert preview.status_code == 200
    assert preview.json()["operation"] == "create"
    confirmed = client.post(
        f"/api/coding/tasks/{task_id}/confirm",
        headers=_headers(),
        json={
            "coding_mode_session": "coding-session-001",
            "changes": [{"path": "new.txt", "content": "hello", "preview_id": preview.json()["preview_id"]}],
        },
    )
    assert confirmed.status_code == 200
    assert (workspace / "new.txt").read_text(encoding="utf-8") == "hello"


def test_file_changed_after_preview_conflicts(client_env):
    client, workspace, _ = client_env
    target = workspace / "a.txt"
    target.write_text("old", encoding="utf-8")
    assert _enable(client, workspace).status_code == 200
    task_id = _create(client, workspace).json()["id"]
    preview = client.post(
        f"/api/coding/tasks/{task_id}/previews",
        headers=_headers(),
        json={"path": "a.txt", "content": "new", "coding_mode_session": "coding-session-001"},
    ).json()
    target.write_text("user change", encoding="utf-8")
    conflict = client.post(
        f"/api/coding/tasks/{task_id}/confirm",
        headers=_headers(),
        json={
            "coding_mode_session": "coding-session-001",
            "changes": [{"path": "a.txt", "content": "new", "preview_id": preview["preview_id"]}],
        },
    )
    assert conflict.status_code == 409
    assert target.read_text(encoding="utf-8") == "user change"


def test_preview_token_replay_is_rejected(client_env):
    client, workspace, _ = client_env
    assert _enable(client, workspace).status_code == 200
    task_id = _create(client, workspace).json()["id"]
    preview = client.post(
        f"/api/coding/tasks/{task_id}/previews",
        headers=_headers(),
        json={"path": "a.txt", "content": "one", "coding_mode_session": "coding-session-001"},
    ).json()
    payload = {
        "coding_mode_session": "coding-session-001",
        "changes": [{"path": "a.txt", "content": "one", "preview_id": preview["preview_id"]}],
    }
    assert client.post(f"/api/coding/tasks/{task_id}/confirm", headers=_headers(), json=payload).status_code == 200
    assert client.post(f"/api/coding/tasks/{task_id}/confirm", headers=_headers(), json=payload).status_code == 403


def test_sensitive_and_traversal_paths_remain_blocked(client_env):
    client, workspace, _ = client_env
    assert _enable(client, workspace).status_code == 200
    task_id = _create(client, workspace).json()["id"]
    for path in (".env", "../escape.txt", "data/app.db"):
        response = client.post(
            f"/api/coding/tasks/{task_id}/previews",
            headers=_headers(),
            json={"path": path, "content": "x", "coding_mode_session": "coding-session-001"},
        )
        assert response.status_code == 403


def test_symlink_escape_remains_blocked(client_env):
    client, workspace, _ = client_env
    outside = workspace.parent / "outside-coding-task.txt"
    outside.write_text("secret", encoding="utf-8")
    (workspace / "link.txt").symlink_to(outside)
    assert _enable(client, workspace).status_code == 200
    task_id = _create(client, workspace).json()["id"]
    response = client.get(
        f"/api/coding/tasks/{task_id}/file",
        headers=_headers(),
        params={"path": "link.txt", "coding_mode_session": "coding-session-001"},
    )
    assert response.status_code == 403


def test_shell_disabled_task_can_read_and_preview(client_env):
    client, workspace, _ = client_env
    (workspace / "readme.txt").write_text("old", encoding="utf-8")
    assert _enable(client, workspace).json()["server_shell_enabled"] is False
    task_id = _create(client, workspace).json()["id"]
    read = client.get(
        f"/api/coding/tasks/{task_id}/file",
        headers=_headers(),
        params={"path": "readme.txt", "coding_mode_session": "coding-session-001"},
    )
    preview = client.post(
        f"/api/coding/tasks/{task_id}/previews",
        headers=_headers(),
        json={
            "path": "readme.txt",
            "replacements": [{"old": "old", "new": "new"}],
            "coding_mode_session": "coding-session-001",
        },
    )
    assert read.status_code == 200
    assert preview.status_code == 200
    assert "+new" in preview.json()["diff"]


def test_atomic_multi_file_failure_rolls_back(monkeypatch, tmp_path):
    import routes.coding_mode_routes as routes

    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    first.write_text("first-old", encoding="utf-8")
    second.write_text("second-old", encoding="utf-8")
    real_replace = routes.os.replace
    calls = {"count": 0}

    def fail_second(source, target):
        calls["count"] += 1
        if calls["count"] == 2:
            raise OSError("injected failure")
        return real_replace(source, target)

    monkeypatch.setattr(routes.os, "replace", fail_second)
    with pytest.raises(OSError):
        _atomic_apply_batch(
            [
                {"target": first, "relative_path": "first.txt", "content": "first-new"},
                {"target": second, "relative_path": "second.txt", "content": "second-new"},
            ]
        )
    assert first.read_text(encoding="utf-8") == "first-old"
    assert second.read_text(encoding="utf-8") == "second-old"
    assert not list(tmp_path.glob(".usseus-*.tmp"))


@pytest.mark.skipif(os.name != "nt", reason="Windows read-only cleanup regression")
def test_atomic_write_cleans_read_only_temp_after_replace_failure(tmp_path):
    target = tmp_path / "readonly.txt"
    target.write_text("old", encoding="utf-8")
    os.chmod(target, stat.S_IREAD)

    try:
        with pytest.raises(PermissionError):
            _atomic_write(target, "new")
        assert target.read_text(encoding="utf-8") == "old"
        assert not list(tmp_path.glob(".usseus-write-*.tmp"))
    finally:
        os.chmod(target, stat.S_IREAD | stat.S_IWRITE)


def test_event_sanitization_and_bounds(service, tmp_path):
    safe = sanitize_payload(
        {"api_key": "super-secret", "path": "/Users/example/project/file.py", "output": "x" * 10000}
    )
    encoded = json.dumps(safe)
    assert "super-secret" not in encoded
    assert "/Users/example" not in encoded
    task = _task(service, tmp_path, plan=["one"])
    for _ in range(MAX_EVENTS_PER_TASK + 5):
        service.complete_step(task["id"], "alice", "step-1")
    events = service.list_events(task["id"], "alice", limit=100)
    assert len(events) <= 100
    with service._db() as db:
        from core.database import CodingTaskEvent
        assert db.query(CodingTaskEvent).filter_by(task_id=task["id"]).count() <= MAX_EVENTS_PER_TASK


def test_restart_pauses_active_task_and_interrupts_pending_tool(service, tmp_path):
    task = _task(service, tmp_path)
    service.before_tool(task["id"], "alice", tool_name="read_workspace_file", execution_id="pending-call")
    assert service.recover_interrupted(reason="backend_restart") == 1
    loaded = service.get_task(task["id"], "alice")
    assert loaded["status"] == "paused"
    replay = service.before_tool(task["id"], "alice", tool_name="read_workspace_file", execution_id="pending-call")
    assert replay["execute"] is False
    assert replay["status"] == "interrupted"


def test_restart_resume_preserves_continuation_count(service, tmp_path):
    task = _task(service, tmp_path)
    continued = service.record_provider_outcome(task["id"], "alice", finish_reason="length")
    assert continued["continuation_count"] == 1

    service.recover_interrupted(reason="backend_restart")
    resumed = service.resume(task["id"], "alice")

    assert resumed["status"] == "continuing"
    assert resumed["continuation_count"] == 1


def test_rejected_previews_do_not_auto_resume(service, tmp_path):
    task = _task(service, tmp_path)
    service.mark_preview(task["id"], "alice", {"preview_id": "p1", "path": "a.txt", "operation": "create"})
    rejected = service.reject_previews(task["id"], "alice", ["p1"])
    assert rejected["status"] == "paused"
    assert rejected["waiting_for_confirmation"] is False


def test_manual_resume_can_rebind_after_restart(client_env):
    client, workspace, service = client_env
    assert _enable(client, workspace, session="coding-session-001").status_code == 200
    task_id = _create(client, workspace, session="coding-session-001").json()["id"]
    service.recover_interrupted(reason="backend_restart")
    assert _enable(client, workspace, session="coding-session-002").status_code == 200
    resumed = client.post(
        f"/api/coding/tasks/{task_id}/resume",
        headers=_headers(),
        json={"coding_mode_session": "coding-session-002"},
    )
    assert resumed.status_code == 200
    assert resumed.json()["coding_mode_session"] == "coding-session-002"
    assert resumed.json()["status"] == "continuing"


def test_cancelled_task_cannot_apply_pending_preview(client_env):
    client, workspace, _ = client_env
    assert _enable(client, workspace).status_code == 200
    task_id = _create(client, workspace).json()["id"]
    preview = client.post(
        f"/api/coding/tasks/{task_id}/previews",
        headers=_headers(),
        json={"path": "cancelled.txt", "content": "no", "coding_mode_session": "coding-session-001"},
    ).json()
    assert client.post(
        f"/api/coding/tasks/{task_id}/cancel",
        headers=_headers(),
        json={"coding_mode_session": "coding-session-001"},
    ).status_code == 200
    response = client.post(
        f"/api/coding/tasks/{task_id}/confirm",
        headers=_headers(),
        json={
            "coding_mode_session": "coding-session-001",
            "changes": [{"path": "cancelled.txt", "content": "no", "preview_id": preview["preview_id"]}],
        },
    )
    assert response.status_code == 409
    assert not (workspace / "cancelled.txt").exists()


def test_finish_event_normalizes_provider_token_limits():
    from src.llm_core import _stream_finish_event

    event = _stream_finish_event("max_output_tokens")
    assert '"type": "finish"' in event
    assert '"finish_reason": "length"' in event
