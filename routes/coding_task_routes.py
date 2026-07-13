"""Owner-scoped API for durable Coding Mode tasks and safe file tools."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from core.middleware import require_admin
from routes.coding_mode_routes import (
    MAX_FILE_READ,
    MAX_SEARCH_RESULTS,
    MAX_WRITE_CHARS,
    _atomic_apply_batch,
    _diff_for,
    _validate_parent,
)
from routes.shell_routes import _reject_cross_site
from src.auth_helpers import effective_user
from src.coding_mode import (
    consume_preview_token,
    create_preview_token,
    file_hash,
    preview_confirmation_lock,
    require_coding_mode,
    revoke_preview_token,
    resolve_workspace_path,
    resolve_workspace_root,
    validate_preview_token,
)
from src.coding_tasks import get_coding_task_service

MAX_TASK_DIFF_CHARS = 120_000
MAX_TASK_FILE_CHANGES = 20


class CodingTaskCreate(BaseModel):
    objective: str = Field(min_length=1, max_length=12_000)
    session_id: str = Field(min_length=8, max_length=128)
    workspace: str
    coding_mode_session: Optional[str] = None
    provider: Optional[str] = Field(default=None, max_length=160)
    model: Optional[str] = Field(default=None, max_length=200)
    plan: Optional[List[Any]] = None


class TaskAction(BaseModel):
    coding_mode_session: Optional[str] = None


class TaskComplete(TaskAction):
    summary: str = Field(default="", max_length=8_000)


class TaskStep(TaskAction):
    step_id: str


class TaskValidation(TaskAction):
    status: str
    summary: str = Field(default="", max_length=4_000)


class ProviderOutcome(TaskAction):
    finish_reason: Optional[str] = None
    explicit_completion: bool = False
    stream_closed: bool = False
    transport_error: Optional[str] = None
    incomplete_tool_call: bool = False
    completion_summary: Optional[str] = None


class ExactReplacement(BaseModel):
    old: str
    new: str
    replace_all: bool = False


class TaskPreviewRequest(BaseModel):
    path: str
    content: Optional[str] = None
    replacements: Optional[List[ExactReplacement]] = None
    coding_mode_session: Optional[str] = None


class TaskConfirmChange(BaseModel):
    path: str
    content: str
    preview_id: str
    coding_mode_session: Optional[str] = None


class TaskConfirmRequest(BaseModel):
    changes: List[TaskConfirmChange]
    coding_mode_session: Optional[str] = None


class TaskRejectRequest(TaskAction):
    preview_ids: List[str]


def _owner(request: Request) -> str:
    return effective_user(request) or "single-user"


def _task_root(request: Request, task_id: str) -> str:
    service = get_coding_task_service()
    try:
        root = service.get_workspace_root(task_id, _owner(request))
    except LookupError:
        raise HTTPException(404, "Coding task not found")
    resolved = resolve_workspace_root(root)
    if resolved != root:
        raise HTTPException(409, "Task workspace is no longer available")
    return resolved


def _task_or_404(request: Request, task_id: str) -> Dict[str, Any]:
    try:
        return get_coding_task_service().get_task(task_id, _owner(request))
    except LookupError:
        raise HTTPException(404, "Coding task not found")


def _require_task_permission(
    request: Request,
    task_id: str,
    coding_session: str | None,
    *,
    allow_rebind: bool = False,
) -> str:
    task = _task_or_404(request, task_id)
    if coding_session and coding_session != task["coding_mode_session"]:
        if not allow_rebind:
            raise HTTPException(403, "Coding task session does not match")
        require_coding_mode(request, coding_session)
        try:
            get_coding_task_service().rebind_coding_session(task_id, _owner(request), coding_session)
        except ValueError as exc:
            raise HTTPException(409, str(exc))
        return coding_session
    session_id = coding_session or task["coding_mode_session"]
    require_coding_mode(request, session_id)
    return session_id


def _proposed_content(target: Path, body: TaskPreviewRequest) -> str:
    if body.content is not None and body.replacements:
        raise HTTPException(400, "Use content or replacements, not both")
    if body.content is not None:
        return body.content
    if not body.replacements:
        raise HTTPException(400, "content or replacements is required")
    if not target.exists() or not target.is_file():
        raise HTTPException(400, "Exact replacements require an existing file")
    content = target.read_text(encoding="utf-8", errors="strict")
    for edit in body.replacements[:50]:
        matches = content.count(edit.old)
        if matches == 0:
            raise HTTPException(409, "Replacement source was not found; refresh the preview")
        if matches > 1 and not edit.replace_all:
            raise HTTPException(409, "Replacement source is not unique")
        content = content.replace(edit.old, edit.new, -1 if edit.replace_all else 1)
    return content


def setup_coding_task_routes() -> APIRouter:
    router = APIRouter(prefix="/api/coding/tasks", tags=["coding-tasks"])

    @router.post("")
    async def create_task(request: Request, body: CodingTaskCreate) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        require_coding_mode(request, body.coding_mode_session or body.session_id)
        root = resolve_workspace_root(body.workspace)
        try:
            return get_coding_task_service().create_task(
                owner=_owner(request),
                session_id=body.session_id,
                coding_mode_session=body.coding_mode_session or body.session_id,
                workspace_root=root,
                objective=body.objective,
                provider=body.provider,
                model=body.model,
                plan=body.plan,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    @router.get("")
    def list_tasks(request: Request, limit: int = Query(default=50, ge=1, le=100)) -> Dict[str, Any]:
        require_admin(request)
        return {"tasks": get_coding_task_service().list_tasks(_owner(request), limit=limit)}

    @router.get("/{task_id}")
    def get_task(request: Request, task_id: str) -> Dict[str, Any]:
        require_admin(request)
        return _task_or_404(request, task_id)

    @router.get("/{task_id}/events")
    def get_events(
        request: Request,
        task_id: str,
        after: int = Query(default=0, ge=0),
        limit: int = Query(default=100, ge=1, le=100),
    ) -> Dict[str, Any]:
        require_admin(request)
        _task_or_404(request, task_id)
        events = get_coding_task_service().list_events(task_id, _owner(request), after=after, limit=limit)
        return {"events": events, "next_after": events[-1]["sequence"] if events else after}

    @router.post("/{task_id}/resume")
    async def resume(request: Request, task_id: str, body: TaskAction) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        _require_task_permission(
            request, task_id, body.coding_mode_session, allow_rebind=True
        )
        try:
            task = get_coding_task_service().resume(task_id, _owner(request))
        except ValueError as exc:
            raise HTTPException(409, str(exc))
        return {**task, "continuation_state": get_coding_task_service().continuation_state(task_id, _owner(request))}

    @router.post("/{task_id}/pause")
    async def pause(request: Request, task_id: str, body: TaskAction) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        _require_task_permission(request, task_id, body.coding_mode_session)
        return get_coding_task_service().pause(task_id, _owner(request))

    @router.post("/{task_id}/cancel")
    async def cancel(request: Request, task_id: str, body: TaskAction) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        _require_task_permission(request, task_id, body.coding_mode_session)
        return get_coding_task_service().cancel(task_id, _owner(request))

    @router.post("/{task_id}/complete")
    async def complete(request: Request, task_id: str, body: TaskComplete) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        _require_task_permission(request, task_id, body.coding_mode_session)
        try:
            return get_coding_task_service().complete(task_id, _owner(request), body.summary)
        except ValueError as exc:
            raise HTTPException(409, str(exc))

    @router.post("/{task_id}/steps/complete")
    async def complete_step(request: Request, task_id: str, body: TaskStep) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        _require_task_permission(request, task_id, body.coding_mode_session)
        return get_coding_task_service().complete_step(task_id, _owner(request), body.step_id)

    @router.post("/{task_id}/validation")
    async def validation(request: Request, task_id: str, body: TaskValidation) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        _require_task_permission(request, task_id, body.coding_mode_session)
        return get_coding_task_service().record_validation(
            task_id, _owner(request), status=body.status, summary=body.summary
        )

    @router.post("/{task_id}/provider-outcome")
    async def provider_outcome(request: Request, task_id: str, body: ProviderOutcome) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        _require_task_permission(request, task_id, body.coding_mode_session)
        return get_coding_task_service().record_provider_outcome(
            task_id,
            _owner(request),
            finish_reason=body.finish_reason,
            explicit_completion=body.explicit_completion,
            stream_closed=body.stream_closed,
            transport_error=body.transport_error,
            incomplete_tool_call=body.incomplete_tool_call,
            completion_summary=body.completion_summary,
        )

    @router.get("/{task_id}/files")
    def list_files(
        request: Request,
        task_id: str,
        path: str = Query(default=""),
        coding_mode_session: str = Query(default=""),
        cursor: int = Query(default=0, ge=0),
        limit: int = Query(default=100, ge=1, le=200),
    ) -> Dict[str, Any]:
        require_admin(request)
        _require_task_permission(request, task_id, coding_mode_session or None)
        root = _task_root(request, task_id)
        target = Path(resolve_workspace_path(root, path or ".", must_exist=True))
        if not target.is_dir():
            raise HTTPException(400, "Path is not a directory")
        visible = []
        for child in sorted(target.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower())):
            try:
                resolve_workspace_path(root, str(child), must_exist=True)
            except HTTPException:
                continue
            visible.append(child)
        page = visible[cursor:cursor + limit]
        return {
            "entries": [
                {
                    "name": child.name,
                    "path": str(child.relative_to(Path(root))),
                    "is_dir": child.is_dir(),
                    "size": child.stat().st_size if child.is_file() else None,
                }
                for child in page
            ],
            "next_cursor": cursor + len(page) if cursor + len(page) < len(visible) else None,
        }

    @router.get("/{task_id}/file")
    def read_file(
        request: Request,
        task_id: str,
        path: str,
        coding_mode_session: str = Query(default=""),
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=50_000, ge=1, le=MAX_FILE_READ),
    ) -> Dict[str, Any]:
        require_admin(request)
        _require_task_permission(request, task_id, coding_mode_session or None)
        root = _task_root(request, task_id)
        target = Path(resolve_workspace_path(root, path, must_exist=True))
        if not target.is_file():
            raise HTTPException(400, "Path is not a file")
        content = target.read_text(encoding="utf-8", errors="replace")
        chunk = content[offset:offset + limit]
        return {
            "path": str(target.relative_to(Path(root))),
            "content": chunk,
            "sha256": file_hash(target),
            "size": target.stat().st_size,
            "next_offset": offset + len(chunk) if offset + len(chunk) < len(content) else None,
        }

    @router.get("/{task_id}/metadata")
    def metadata(
        request: Request,
        task_id: str,
        path: str,
        coding_mode_session: str = Query(default=""),
    ) -> Dict[str, Any]:
        require_admin(request)
        _require_task_permission(request, task_id, coding_mode_session or None)
        root = _task_root(request, task_id)
        target = Path(resolve_workspace_path(root, path, must_exist=True))
        if not target.is_file():
            raise HTTPException(400, "Path is not a file")
        stat = target.stat()
        return {
            "path": str(target.relative_to(Path(root))),
            "sha256": file_hash(target),
            "size": stat.st_size,
            "modified_ns": stat.st_mtime_ns,
        }

    @router.get("/{task_id}/search")
    def search(
        request: Request,
        task_id: str,
        query: str = Query(min_length=1, max_length=500),
        path: str = Query(default=""),
        coding_mode_session: str = Query(default=""),
        cursor: int = Query(default=0, ge=0),
        limit: int = Query(default=50, ge=1, le=MAX_SEARCH_RESULTS),
    ) -> Dict[str, Any]:
        require_admin(request)
        _require_task_permission(request, task_id, coding_mode_session or None)
        root = _task_root(request, task_id)
        start = Path(resolve_workspace_path(root, path or ".", must_exist=True))
        needle = query.casefold()
        matches = []
        for candidate in sorted(start.rglob("*")):
            if len(matches) > cursor + limit:
                break
            if not candidate.is_file() or candidate.stat().st_size > MAX_FILE_READ:
                continue
            try:
                resolve_workspace_path(root, str(candidate), must_exist=True)
                lines = candidate.read_text(encoding="utf-8", errors="replace").splitlines()
            except (HTTPException, OSError):
                continue
            for line_number, line in enumerate(lines, start=1):
                if needle in line.casefold():
                    matches.append({"path": str(candidate.relative_to(Path(root))), "line": line_number, "text": line[:500]})
                    if len(matches) > cursor + limit:
                        break
        page = matches[cursor:cursor + limit]
        return {"matches": page, "next_cursor": cursor + len(page) if len(matches) > cursor + len(page) else None}

    @router.post("/{task_id}/previews")
    async def create_preview(request: Request, task_id: str, body: TaskPreviewRequest) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        session_id = _require_task_permission(request, task_id, body.coding_mode_session)
        if _task_or_404(request, task_id)["status"] == "cancelled":
            raise HTTPException(409, "Coding task is cancelled")
        root = _task_root(request, task_id)
        target = Path(resolve_workspace_path(root, body.path, must_exist=False))
        _validate_parent(target)
        content = _proposed_content(target, body)
        if len(content) > MAX_WRITE_CHARS:
            raise HTTPException(413, "File content is too large")
        relative_path = str(target.relative_to(Path(root)))
        base_hash = file_hash(target)
        operation = "modify" if base_hash is not None else "create"
        preview = create_preview_token(
            request,
            session_id,
            root,
            relative_path,
            content,
            base_hash=base_hash,
            operation=operation,
            task_id=task_id,
        )
        diff = _diff_for(str(target), content)
        response = {
            **preview,
            "path": relative_path,
            "diff": diff[:MAX_TASK_DIFF_CHARS],
            "diff_truncated": len(diff) > MAX_TASK_DIFF_CHARS,
            "size": len(content.encode("utf-8")),
        }
        get_coding_task_service().mark_preview(task_id, _owner(request), response)
        return response

    @router.get("/{task_id}/previews")
    def pending_previews(request: Request, task_id: str) -> Dict[str, Any]:
        require_admin(request)
        task = _task_or_404(request, task_id)
        return {"previews": list((task.get("last_checkpoint") or {}).get("pending_previews") or [])}

    @router.post("/{task_id}/previews/reject")
    async def reject_previews(request: Request, task_id: str, body: TaskRejectRequest) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        session_id = _require_task_permission(request, task_id, body.coding_mode_session)
        for preview_id in body.preview_ids[:MAX_TASK_FILE_CHANGES]:
            revoke_preview_token(request, session_id, preview_id, task_id=task_id)
        return get_coding_task_service().reject_previews(
            task_id, _owner(request), body.preview_ids[:MAX_TASK_FILE_CHANGES]
        )

    @router.post("/{task_id}/confirm")
    async def confirm(request: Request, task_id: str, body: TaskConfirmRequest) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        session_id = _require_task_permission(request, task_id, body.coding_mode_session)
        if _task_or_404(request, task_id)["status"] == "cancelled":
            raise HTTPException(409, "Coding task is cancelled")
        if not body.changes or len(body.changes) > MAX_TASK_FILE_CHANGES:
            raise HTTPException(400, f"Confirmation batch must contain 1-{MAX_TASK_FILE_CHANGES} changes")
        root = _task_root(request, task_id)
        prepared: list[dict[str, Any]] = []
        seen_paths = set()
        seen_tokens = set()
        with preview_confirmation_lock():
            for change in body.changes:
                change_session = change.coding_mode_session or session_id
                if change_session != session_id:
                    raise HTTPException(403, "Coding task session does not match")
                if len(change.content or "") > MAX_WRITE_CHARS:
                    raise HTTPException(413, "File content is too large")
                target = Path(resolve_workspace_path(root, change.path, must_exist=False))
                _validate_parent(target)
                relative_path = str(target.relative_to(Path(root)))
                if relative_path in seen_paths or change.preview_id in seen_tokens:
                    raise HTTPException(400, "Duplicate path or preview token in confirmation")
                seen_paths.add(relative_path)
                seen_tokens.add(change.preview_id)
                preview = validate_preview_token(
                    request,
                    session_id,
                    change.preview_id,
                    root,
                    relative_path,
                    change.content,
                    task_id=task_id,
                )
                if file_hash(target) != preview.get("base_hash"):
                    raise HTTPException(409, f"File changed after preview: {relative_path}")
                if preview.get("operation") == "create" and target.exists():
                    raise HTTPException(409, f"New file already exists: {relative_path}")
                prepared.append({"target": target, "relative_path": relative_path, "content": change.content, "change": change})
            try:
                applied = _atomic_apply_batch(prepared)
            except Exception as exc:
                raise HTTPException(500, "Atomic file batch could not be applied") from exc
            for item in prepared:
                change = item["change"]
                consume_preview_token(
                    request,
                    session_id,
                    change.preview_id,
                    root,
                    item["relative_path"],
                    change.content,
                    task_id=task_id,
                )
        get_coding_task_service().mark_confirmed(
            task_id,
            _owner(request),
            [item["change"].preview_id for item in prepared],
            [item["relative_path"] for item in prepared],
        )
        return {"ok": True, "changes": applied}

    return router
