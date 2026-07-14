"""Guarded Coding Mode endpoints for local workspace file edits."""

from __future__ import annotations

import difflib
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from core.middleware import require_admin
from routes.shell_routes import _reject_cross_site
from src.coding_mode import (
    coding_session_id,
    content_hash,
    consume_preview_token,
    create_preview_token,
    disable_coding_mode,
    disable_shell_permission,
    enable_coding_mode,
    enable_shell_permission,
    file_hash,
    is_coding_mode_enabled,
    is_shell_permission_enabled,
    preview_confirmation_lock,
    require_coding_mode,
    resolve_workspace_path,
    resolve_workspace_root,
    safe_display_path,
    validate_preview_token,
)
from src.tool_security import is_shell_enabled

MAX_FILE_READ = 200_000
MAX_WRITE_CHARS = 1_000_000
MAX_BATCH_CHANGES = 20
MAX_LIST_ENTRIES = 200
MAX_SEARCH_RESULTS = 200


class CodingModeRequest(BaseModel):
    confirm: bool = False
    coding_mode_session: str | None = None
    workspace: str | None = None


class WorkspaceFileRequest(BaseModel):
    path: str
    content: str = ""
    preview_id: str | None = None
    workspace: str | None = None
    coding_mode_session: str | None = None
    task_id: str | None = None


class WorkspaceBatchRequest(BaseModel):
    changes: List[WorkspaceFileRequest]
    workspace: str | None = None
    coding_mode_session: str | None = None


def _workspace_from_request(raw: str | None) -> str:
    return resolve_workspace_root(raw or "")


def _diff_for(path: str, new_content: str) -> str:
    p = Path(path)
    old = ""
    if p.exists():
        if p.is_dir():
            raise HTTPException(400, "Path is a directory")
        old = p.read_text(encoding="utf-8", errors="replace")
    old_lines = old.splitlines(keepends=True)
    new_lines = (new_content or "").splitlines(keepends=True)
    return "".join(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=f"a/{p.name}",
            tofile=f"b/{p.name}",
            lineterm="",
        )
    )


def _validate_parent(target: Path) -> None:
    parent = target.parent
    if not parent.exists() or not parent.is_dir():
        raise HTTPException(400, "Parent directory does not exist")


def _remove_temp_file(path: str | None) -> None:
    if not path:
        return
    try:
        os.unlink(path)
    except FileNotFoundError:
        return
    except PermissionError:
        # Windows cannot unlink a read-only staged file after a failed replace.
        os.chmod(path, 0o600)
        os.unlink(path)


def _atomic_write(target: Path, content: str) -> int:
    """Flush and atomically replace one UTF-8 file on the same filesystem."""
    _validate_parent(target)
    previous_mode = target.stat().st_mode & 0o777 if target.exists() else None
    fd, temp_name = tempfile.mkstemp(prefix=".usseus-write-", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            data = (content or "").encode("utf-8")
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if previous_mode is not None:
            os.chmod(temp_name, previous_mode)
        os.replace(temp_name, target)
        try:
            dir_fd = os.open(str(target.parent), os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
        return len(data)
    finally:
        _remove_temp_file(temp_name)


def _atomic_apply_batch(prepared: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Apply an already validated batch and roll back every applied target on failure."""
    staged: list[dict[str, Any]] = []
    applied: list[dict[str, Any]] = []
    try:
        for item in prepared:
            target: Path = item["target"]
            _validate_parent(target)
            existed = target.exists()
            old_bytes = target.read_bytes() if existed else None
            old_mode = target.stat().st_mode & 0o777 if existed else None
            fd, temp_name = tempfile.mkstemp(
                prefix=".usseus-write-", suffix=".tmp", dir=str(target.parent)
            )
            with os.fdopen(fd, "wb") as fh:
                data = (item["content"] or "").encode("utf-8")
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            if old_mode is not None:
                os.chmod(temp_name, old_mode)
            staged.append(
                {
                    **item,
                    "temp_name": temp_name,
                    "existed": existed,
                    "old_bytes": old_bytes,
                    "old_mode": old_mode,
                    "size": len(data),
                }
            )
        for item in staged:
            os.replace(item["temp_name"], item["target"])
            item["temp_name"] = None
            applied.append(item)
    except Exception:
        rollback_error = None
        for item in reversed(applied):
            target = item["target"]
            try:
                if item["existed"]:
                    fd, rollback_name = tempfile.mkstemp(
                        prefix=".usseus-rollback-", suffix=".tmp", dir=str(target.parent)
                    )
                    try:
                        with os.fdopen(fd, "wb") as fh:
                            fh.write(item["old_bytes"] or b"")
                            fh.flush()
                            os.fsync(fh.fileno())
                        if item["old_mode"] is not None:
                            os.chmod(rollback_name, item["old_mode"])
                        os.replace(rollback_name, target)
                    finally:
                        _remove_temp_file(rollback_name)
                else:
                    target.unlink(missing_ok=True)
            except Exception as exc:
                rollback_error = rollback_error or exc
        if rollback_error:
            raise RuntimeError("Atomic batch failed and rollback was incomplete") from rollback_error
        raise
    finally:
        for item in staged:
            if item.get("temp_name"):
                _remove_temp_file(item["temp_name"])
    return [{"path": item["relative_path"], "size": item["size"]} for item in applied]


def setup_coding_mode_routes() -> APIRouter:
    router = APIRouter(prefix="/api/coding-mode", tags=["coding-mode"])

    @router.get("/status")
    def status(
        request: Request,
        workspace: str = Query(default=""),
        coding_mode_session: str = Query(default=""),
    ) -> Dict[str, Any]:
        require_admin(request)
        session_id = coding_session_id(request, coding_mode_session)
        workspace_root = ""
        try:
            workspace_root = _workspace_from_request(workspace)
        except HTTPException:
            workspace_root = ""
        enabled = is_coding_mode_enabled(request, session_id)
        shell_permission = is_shell_permission_enabled(request, session_id)
        server_enabled = is_shell_enabled()
        return {
            "server_shell_enabled": server_enabled,
            "coding_mode_enabled": enabled,
            "shell_permission_enabled": shell_permission,
            "workspace_root": safe_display_path(workspace_root) if workspace_root else "",
            "allowed": bool(enabled and workspace_root),
            "shell_allowed": bool(server_enabled and enabled and shell_permission and workspace_root),
        }

    @router.post("/enable")
    async def enable(request: Request, body: CodingModeRequest) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        if not body.confirm:
            raise HTTPException(400, "Confirmation is required")
        workspace_root = _workspace_from_request(body.workspace)
        enable_coding_mode(request, body.coding_mode_session)
        shell_permission = is_shell_permission_enabled(request, body.coding_mode_session)
        return {
            "ok": True,
            "server_shell_enabled": is_shell_enabled(),
            "coding_mode_enabled": True,
            "shell_permission_enabled": shell_permission,
            "workspace_root": safe_display_path(workspace_root),
        }

    @router.post("/disable")
    async def disable(request: Request, body: CodingModeRequest) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        disable_coding_mode(request, body.coding_mode_session)
        return {
            "ok": True,
            "server_shell_enabled": is_shell_enabled(),
            "coding_mode_enabled": False,
            "shell_permission_enabled": False,
        }

    @router.post("/enable-shell")
    async def enable_shell(request: Request, body: CodingModeRequest) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        if not body.confirm:
            raise HTTPException(400, "Confirmation is required")
        workspace_root = _workspace_from_request(body.workspace)
        enable_shell_permission(request, body.coding_mode_session)
        return {
            "ok": True,
            "server_shell_enabled": is_shell_enabled(),
            "coding_mode_enabled": is_coding_mode_enabled(request, body.coding_mode_session),
            "shell_permission_enabled": True,
            "workspace_root": safe_display_path(workspace_root),
        }

    @router.post("/disable-shell")
    async def disable_shell(request: Request, body: CodingModeRequest) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        disable_shell_permission(request, body.coding_mode_session)
        return {
            "ok": True,
            "server_shell_enabled": is_shell_enabled(),
            "coding_mode_enabled": is_coding_mode_enabled(request, body.coding_mode_session),
            "shell_permission_enabled": False,
        }

    @router.get("/files")
    def list_files(
        request: Request,
        path: str = Query(default=""),
        workspace: str = Query(default=""),
        coding_mode_session: str = Query(default=""),
        cursor: int = Query(default=0, ge=0),
        limit: int = Query(default=100, ge=1, le=MAX_LIST_ENTRIES),
    ) -> Dict[str, Any]:
        require_admin(request)
        require_coding_mode(request, coding_mode_session)
        root = _workspace_from_request(workspace)
        target = resolve_workspace_path(root, path or ".", must_exist=True)
        p = Path(target)
        if not p.is_dir():
            raise HTTPException(400, "Path is not a directory")
        entries = []
        children = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        page = children[cursor:cursor + limit]
        for child in page:
            try:
                resolved = child.resolve()
                resolve_workspace_path(root, str(resolved), must_exist=True)
            except HTTPException:
                continue
            entries.append(
                {
                    "name": child.name,
                    "path": str(child.relative_to(Path(root))),
                    "is_dir": child.is_dir(),
                    "size": child.stat().st_size if child.is_file() else None,
                }
            )
        next_cursor = cursor + len(page) if cursor + len(page) < len(children) else None
        return {
            "workspace_root": safe_display_path(root),
            "path": str(p.relative_to(Path(root))) if p != Path(root) else ".",
            "entries": entries,
            "cursor": cursor,
            "next_cursor": next_cursor,
            "total": len(children),
        }

    @router.get("/file")
    def read_file(
        request: Request,
        path: str = Query(default=""),
        workspace: str = Query(default=""),
        coding_mode_session: str = Query(default=""),
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=MAX_FILE_READ, ge=1, le=MAX_FILE_READ),
    ) -> Dict[str, Any]:
        require_admin(request)
        require_coding_mode(request, coding_mode_session)
        root = _workspace_from_request(workspace)
        target = resolve_workspace_path(root, path, must_exist=True)
        p = Path(target)
        if not p.is_file():
            raise HTTPException(400, "Path is not a file")
        full_content = p.read_text(encoding="utf-8", errors="replace")
        content = full_content[offset:offset + limit]
        return {
            "workspace_root": safe_display_path(root),
            "path": str(p.relative_to(Path(root))),
            "content": content,
            "sha256": file_hash(p),
            "size": p.stat().st_size,
            "offset": offset,
            "next_offset": offset + len(content) if offset + len(content) < len(full_content) else None,
            "truncated": offset + len(content) < len(full_content),
        }

    @router.get("/metadata")
    def file_metadata(
        request: Request,
        path: str = Query(default=""),
        workspace: str = Query(default=""),
        coding_mode_session: str = Query(default=""),
    ) -> Dict[str, Any]:
        require_admin(request)
        require_coding_mode(request, coding_mode_session)
        root = _workspace_from_request(workspace)
        target = Path(resolve_workspace_path(root, path, must_exist=True))
        if not target.is_file():
            raise HTTPException(400, "Path is not a file")
        stat = target.stat()
        return {
            "path": str(target.relative_to(Path(root))),
            "size": stat.st_size,
            "sha256": file_hash(target),
            "modified_ns": stat.st_mtime_ns,
        }

    @router.get("/search")
    def search_files(
        request: Request,
        query: str = Query(min_length=1, max_length=500),
        path: str = Query(default=""),
        workspace: str = Query(default=""),
        coding_mode_session: str = Query(default=""),
        cursor: int = Query(default=0, ge=0),
        limit: int = Query(default=50, ge=1, le=MAX_SEARCH_RESULTS),
    ) -> Dict[str, Any]:
        require_admin(request)
        require_coding_mode(request, coding_mode_session)
        root = _workspace_from_request(workspace)
        start = Path(resolve_workspace_path(root, path or ".", must_exist=True))
        if not start.is_dir():
            raise HTTPException(400, "Search path is not a directory")
        matches: list[dict[str, Any]] = []
        needle = query.casefold()
        for candidate in sorted(start.rglob("*")):
            if len(matches) >= cursor + limit + 1:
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
                    matches.append(
                        {
                            "path": str(candidate.relative_to(Path(root))),
                            "line": line_number,
                            "text": line[:500],
                        }
                    )
                    if len(matches) >= cursor + limit + 1:
                        break
        page = matches[cursor:cursor + limit]
        return {
            "matches": page,
            "cursor": cursor,
            "next_cursor": cursor + len(page) if len(matches) > cursor + len(page) else None,
        }

    @router.post("/preview-write")
    async def preview_write(request: Request, body: WorkspaceFileRequest) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        require_coding_mode(request, body.coding_mode_session)
        if len(body.content or "") > MAX_WRITE_CHARS:
            raise HTTPException(413, "File content is too large")
        root = _workspace_from_request(body.workspace)
        target = resolve_workspace_path(root, body.path, must_exist=False)
        target_path = Path(target)
        _validate_parent(target_path)
        diff = _diff_for(target, body.content or "")
        relative_path = str(Path(target).relative_to(Path(root)))
        base_hash = file_hash(target_path)
        operation = "modify" if base_hash is not None else "create"
        preview = create_preview_token(
            request,
            body.coding_mode_session,
            root,
            relative_path,
            body.content or "",
            base_hash=base_hash,
            operation=operation,
            task_id=body.task_id,
        )
        return {
            "ok": True,
            "workspace_root": safe_display_path(root),
            "path": relative_path,
            "diff": diff,
            "size": len((body.content or "").encode("utf-8")),
            **preview,
        }

    @router.post("/confirm-write")
    async def confirm_write(request: Request, body: WorkspaceFileRequest) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        require_coding_mode(request, body.coding_mode_session)
        if len(body.content or "") > MAX_WRITE_CHARS:
            raise HTTPException(413, "File content is too large")
        root = _workspace_from_request(body.workspace)
        target = resolve_workspace_path(root, body.path, must_exist=False)
        p = Path(target)
        relative_path = str(p.relative_to(Path(root)))
        with preview_confirmation_lock():
            preview = validate_preview_token(
                request,
                body.coding_mode_session,
                body.preview_id,
                root,
                relative_path,
                body.content or "",
                task_id=body.task_id,
            )
            current_hash = file_hash(p)
            if current_hash != preview.get("base_hash"):
                raise HTTPException(409, "File changed after preview; create a fresh preview.")
            if preview.get("operation") == "create" and p.exists():
                raise HTTPException(409, "New file already exists; create a fresh preview.")
            size = _atomic_write(p, body.content or "")
            consume_preview_token(
                request,
                body.coding_mode_session,
                body.preview_id,
                root,
                relative_path,
                body.content or "",
                task_id=body.task_id,
            )
        return {
            "ok": True,
            "workspace_root": safe_display_path(root),
            "path": relative_path,
            "size": size,
            "sha256": content_hash(body.content or ""),
        }

    @router.post("/confirm-write-batch")
    async def confirm_write_batch(request: Request, body: WorkspaceBatchRequest) -> Dict[str, Any]:
        require_admin(request)
        _reject_cross_site(request)
        require_coding_mode(request, body.coding_mode_session)
        if not body.changes or len(body.changes) > MAX_BATCH_CHANGES:
            raise HTTPException(400, f"Batch must contain 1-{MAX_BATCH_CHANGES} changes")
        root = _workspace_from_request(body.workspace)
        prepared: list[dict[str, Any]] = []
        seen_paths = set()
        seen_tokens = set()
        with preview_confirmation_lock():
            for change in body.changes:
                if len(change.content or "") > MAX_WRITE_CHARS:
                    raise HTTPException(413, "File content is too large")
                target = Path(resolve_workspace_path(root, change.path, must_exist=False))
                _validate_parent(target)
                relative_path = str(target.relative_to(Path(root)))
                if relative_path in seen_paths or change.preview_id in seen_tokens:
                    raise HTTPException(400, "Duplicate path or preview token in batch")
                seen_paths.add(relative_path)
                seen_tokens.add(change.preview_id)
                preview = validate_preview_token(
                    request,
                    change.coding_mode_session or body.coding_mode_session,
                    change.preview_id,
                    root,
                    relative_path,
                    change.content or "",
                    task_id=change.task_id,
                )
                current_hash = file_hash(target)
                if current_hash != preview.get("base_hash"):
                    raise HTTPException(409, f"File changed after preview: {relative_path}")
                if preview.get("operation") == "create" and target.exists():
                    raise HTTPException(409, f"New file already exists: {relative_path}")
                prepared.append(
                    {
                        "target": target,
                        "relative_path": relative_path,
                        "content": change.content or "",
                        "change": change,
                    }
                )
            try:
                applied = _atomic_apply_batch(prepared)
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(500, "Atomic file batch could not be applied") from exc
            for item in prepared:
                change = item["change"]
                consume_preview_token(
                    request,
                    change.coding_mode_session or body.coding_mode_session,
                    change.preview_id,
                    root,
                    item["relative_path"],
                    change.content or "",
                    task_id=change.task_id,
                )
        return {"ok": True, "changes": applied}

    return router
