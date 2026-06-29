"""Guarded Coding Mode endpoints for local workspace file edits."""

from __future__ import annotations

import difflib
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from core.middleware import require_admin
from routes.shell_routes import _reject_cross_site
from src.coding_mode import (
    coding_session_id,
    consume_preview_token,
    create_preview_token,
    disable_coding_mode,
    disable_shell_permission,
    enable_coding_mode,
    enable_shell_permission,
    is_coding_mode_enabled,
    is_shell_permission_enabled,
    require_coding_mode,
    resolve_workspace_path,
    resolve_workspace_root,
    safe_display_path,
)
from src.tool_security import is_shell_enabled

MAX_FILE_READ = 200_000
MAX_WRITE_CHARS = 1_000_000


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
    ) -> Dict[str, Any]:
        require_admin(request)
        require_coding_mode(request, coding_mode_session)
        root = _workspace_from_request(workspace)
        target = resolve_workspace_path(root, path or ".", must_exist=True)
        p = Path(target)
        if not p.is_dir():
            raise HTTPException(400, "Path is not a directory")
        entries = []
        for child in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:500]:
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
        return {"workspace_root": safe_display_path(root), "path": str(p), "entries": entries}

    @router.get("/file")
    def read_file(
        request: Request,
        path: str = Query(default=""),
        workspace: str = Query(default=""),
        coding_mode_session: str = Query(default=""),
    ) -> Dict[str, Any]:
        require_admin(request)
        require_coding_mode(request, coding_mode_session)
        root = _workspace_from_request(workspace)
        target = resolve_workspace_path(root, path, must_exist=True)
        p = Path(target)
        if not p.is_file():
            raise HTTPException(400, "Path is not a file")
        content = p.read_text(encoding="utf-8", errors="replace")[:MAX_FILE_READ]
        return {
            "workspace_root": safe_display_path(root),
            "path": str(p.relative_to(Path(root))),
            "content": content,
            "truncated": p.stat().st_size > MAX_FILE_READ,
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
        diff = _diff_for(target, body.content or "")
        relative_path = str(Path(target).relative_to(Path(root)))
        preview = create_preview_token(
            request,
            body.coding_mode_session,
            root,
            relative_path,
            body.content or "",
        )
        return {
            "ok": True,
            "workspace_root": safe_display_path(root),
            "path": relative_path,
            "diff": diff,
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
        consume_preview_token(
            request,
            body.coding_mode_session,
            body.preview_id,
            root,
            relative_path,
            body.content or "",
        )
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body.content or "", encoding="utf-8")
        return {
            "ok": True,
            "workspace_root": safe_display_path(root),
            "path": relative_path,
            "size": p.stat().st_size,
        }

    return router
