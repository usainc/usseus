"""Session-scoped Coding Mode permission helpers."""

from __future__ import annotations

import os
import re
import hashlib
import secrets
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import HTTPException, Request

from src.auth_helpers import effective_user
from src.tool_execution import vet_workspace
from src.tool_security import is_shell_enabled

CODING_SESSION_HEADER = "X-Coding-Mode-Session"
CODING_SESSION_FIELD = "coding_mode_session"
GRANT_TTL_SECONDS = 60 * 60
PREVIEW_TTL_SECONDS = 10 * 60

_GRANTS: Dict[str, Dict[str, Any]] = {}
_SHELL_GRANTS: Dict[str, Dict[str, Any]] = {}
_PREVIEW_TOKENS: Dict[str, Dict[str, Any]] = {}
_PREVIEW_LOCK = threading.RLock()

_DANGEROUS_COMMAND_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\brm\s+-[^\n]*r[^\n]*f\b", re.I),
    re.compile(r"\bdel\s+/(?:s|q)\b", re.I),
    re.compile(r"\brmdir\s+/(?:s|q)\b", re.I),
    re.compile(r"\bformat\b", re.I),
    re.compile(r"\bdiskpart\b", re.I),
    re.compile(r"\bpowershell(?:\.exe)?\s+-(?:enc|encodedcommand)\b", re.I),
    re.compile(r"\binvoke-webrequest\b[^\n|]*\|\s*iex\b", re.I),
    re.compile(r"\bcurl\b[^\n|]*\|\s*(?:sh|bash|powershell|iex)\b", re.I),
    re.compile(r"\bwget\b[^\n|]*\|\s*(?:sh|bash|powershell|iex)\b", re.I),
    re.compile(r"\bgit\s+push\b", re.I),
    re.compile(r"\bgit\s+reset\s+--hard\b", re.I),
    re.compile(r"\bgit\s+clean\s+-[^\n]*[fd]", re.I),
    re.compile(r"\bgit\s+config\s+--global\b", re.I),
    re.compile(r"\bssh-key(?:gen|scan|add)?\b", re.I),
    re.compile(r"\bgh\s+auth\b", re.I),
    re.compile(r"\bnpm\s+publish\b", re.I),
    re.compile(r"\bpip\s+install\s+-r\b", re.I),
    re.compile(r"\bdocker\s+run\b[^\n]*--privileged\b", re.I),
)

_DENY_BASENAMES = {
    ".env",
    "app.db",
}
_DENY_DIRS = {
    ".git",
    "data",
    "logs",
    "node_modules",
    "__pycache__",
}
_DENY_SUFFIXES = {
    ".pem",
    ".key",
    ".sqlite",
    ".sqlite3",
    ".db",
}
_DENY_NAME_RE = re.compile(r"(secret|token)", re.I)


def _prune_expired() -> None:
    now = time.time()
    for key, grant in list(_GRANTS.items()):
        if grant.get("expires_at", 0) <= now:
            _GRANTS.pop(key, None)
            _drop_preview_tokens_for_grant(key)
    for key, grant in list(_SHELL_GRANTS.items()):
        if grant.get("expires_at", 0) <= now:
            _SHELL_GRANTS.pop(key, None)
    for key, preview in list(_PREVIEW_TOKENS.items()):
        if preview.get("expires_at", 0) <= now:
            _PREVIEW_TOKENS.pop(key, None)


def _drop_preview_tokens_for_grant(grant_key: str) -> None:
    for preview_id, preview in list(_PREVIEW_TOKENS.items()):
        if preview.get("grant_key") == grant_key:
            _PREVIEW_TOKENS.pop(preview_id, None)


def coding_session_id(request: Request, explicit: Optional[str] = None) -> str:
    sid = (explicit or "").strip()
    if not sid:
        sid = (request.headers.get(CODING_SESSION_HEADER) or "").strip()
    if not sid:
        return ""
    if not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", sid):
        return ""
    return sid


def _grant_key(request: Request, explicit: Optional[str] = None) -> str:
    sid = coding_session_id(request, explicit)
    if not sid:
        return ""
    owner = effective_user(request) or "single-user"
    return f"{owner}:{sid}"


def enable_coding_mode(request: Request, explicit: Optional[str] = None) -> None:
    key = _grant_key(request, explicit)
    if not key:
        raise HTTPException(status_code=400, detail="Coding mode session id is required")
    _prune_expired()
    _GRANTS[key] = {"enabled": True, "expires_at": time.time() + GRANT_TTL_SECONDS}


def disable_coding_mode(request: Request, explicit: Optional[str] = None) -> None:
    key = _grant_key(request, explicit)
    if key:
        _GRANTS.pop(key, None)
        _SHELL_GRANTS.pop(key, None)
        _drop_preview_tokens_for_grant(key)


def is_coding_mode_enabled(request: Request, explicit: Optional[str] = None) -> bool:
    key = _grant_key(request, explicit)
    if not key:
        return False
    _prune_expired()
    grant = _GRANTS.get(key)
    return bool(grant and grant.get("enabled") and grant.get("expires_at", 0) > time.time())


def require_coding_mode(request: Request, explicit: Optional[str] = None) -> None:
    if not is_coding_mode_enabled(request, explicit):
        raise HTTPException(403, "Coding Mode permission is not enabled for this session.")


def enable_shell_permission(request: Request, explicit: Optional[str] = None) -> None:
    if not is_shell_enabled():
        raise HTTPException(403, "Shell access is disabled by server configuration.")
    require_coding_mode(request, explicit)
    key = _grant_key(request, explicit)
    if not key:
        raise HTTPException(status_code=400, detail="Coding mode session id is required")
    _prune_expired()
    _SHELL_GRANTS[key] = {"enabled": True, "expires_at": time.time() + GRANT_TTL_SECONDS}


def disable_shell_permission(request: Request, explicit: Optional[str] = None) -> None:
    key = _grant_key(request, explicit)
    if key:
        _SHELL_GRANTS.pop(key, None)


def is_shell_permission_enabled(request: Request, explicit: Optional[str] = None) -> bool:
    key = _grant_key(request, explicit)
    if not key:
        return False
    _prune_expired()
    grant = _SHELL_GRANTS.get(key)
    return bool(grant and grant.get("enabled") and grant.get("expires_at", 0) > time.time())


def require_shell_permission(request: Request, explicit: Optional[str] = None) -> None:
    if not is_shell_enabled():
        raise HTTPException(403, "Shell access is disabled by server configuration.")
    require_coding_mode(request, explicit)
    if not is_shell_permission_enabled(request, explicit):
        raise HTTPException(403, "Shell permission is not enabled for this session.")


def content_hash(content: str) -> str:
    return hashlib.sha256((content or "").encode("utf-8")).hexdigest()


def file_hash(path: str | Path) -> str | None:
    p = Path(path)
    if not p.exists():
        return None
    if not p.is_file():
        raise HTTPException(400, "Path is not a file")
    digest = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(128 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def preview_confirmation_lock():
    """Serialize preview validation, atomic replacement, and token consume."""
    with _PREVIEW_LOCK:
        yield


def _preview_binding(
    request: Request,
    explicit: Optional[str],
    workspace_root: str,
    relative_path: str,
    content: str,
) -> Dict[str, Any]:
    key = _grant_key(request, explicit)
    if not key:
        raise HTTPException(status_code=400, detail="Coding mode session id is required")
    return {
        "grant_key": key,
        "workspace_root": os.path.normcase(str(Path(workspace_root).resolve())),
        "relative_path": str(relative_path).replace("\\", "/"),
        "content_hash": content_hash(content),
    }


def create_preview_token(
    request: Request,
    explicit: Optional[str],
    workspace_root: str,
    relative_path: str,
    content: str,
    *,
    base_hash: str | None = None,
    operation: str | None = None,
    task_id: str | None = None,
) -> Dict[str, Any]:
    with _PREVIEW_LOCK:
        _prune_expired()
        preview_id = secrets.token_urlsafe(32)
        expires_at = time.time() + PREVIEW_TTL_SECONDS
        _PREVIEW_TOKENS[preview_id] = {
            **_preview_binding(request, explicit, workspace_root, relative_path, content),
            "base_hash": base_hash,
            "operation": operation or ("modify" if base_hash else "create"),
            "task_id": task_id,
            "expires_at": expires_at,
        }
    return {
        "preview_id": preview_id,
        "expires_at": expires_at,
        "ttl_seconds": PREVIEW_TTL_SECONDS,
        "base_hash": base_hash,
        "new_hash": content_hash(content),
        "operation": operation or ("modify" if base_hash else "create"),
    }


def validate_preview_token(
    request: Request,
    explicit: Optional[str],
    preview_id: Optional[str],
    workspace_root: str,
    relative_path: str,
    content: str,
    *,
    task_id: str | None = None,
) -> Dict[str, Any]:
    with _PREVIEW_LOCK:
        _prune_expired()
        token = (preview_id or "").strip()
        if not token:
            raise HTTPException(403, "Preview token is required before writing.")
        preview = _PREVIEW_TOKENS.get(token)
        if not preview:
            raise HTTPException(403, "Preview token is invalid or expired.")
        expected = _preview_binding(request, explicit, workspace_root, relative_path, content)
        for key, value in expected.items():
            if preview.get(key) != value:
                raise HTTPException(403, "Preview token does not match this write.")
        if task_id is not None and preview.get("task_id") != task_id:
            raise HTTPException(403, "Preview token does not match this coding task.")
        return dict(preview)


def consume_preview_token(
    request: Request,
    explicit: Optional[str],
    preview_id: Optional[str],
    workspace_root: str,
    relative_path: str,
    content: str,
    *,
    task_id: str | None = None,
) -> None:
    with _PREVIEW_LOCK:
        validate_preview_token(
            request,
            explicit,
            preview_id,
            workspace_root,
            relative_path,
            content,
            task_id=task_id,
        )
        _PREVIEW_TOKENS.pop((preview_id or "").strip(), None)


def revoke_preview_token(
    request: Request,
    explicit: Optional[str],
    preview_id: Optional[str],
    *,
    task_id: str | None = None,
) -> bool:
    """Revoke a pending preview owned by this user/session/task."""
    with _PREVIEW_LOCK:
        _prune_expired()
        token = (preview_id or "").strip()
        preview = _PREVIEW_TOKENS.get(token)
        if not preview:
            return False
        key = _grant_key(request, explicit)
        if not key or preview.get("grant_key") != key:
            raise HTTPException(403, "Preview token does not match this session.")
        if task_id is not None and preview.get("task_id") != task_id:
            raise HTTPException(403, "Preview token does not match this coding task.")
        _PREVIEW_TOKENS.pop(token, None)
        return True


def dangerous_command_reason(command: str) -> Optional[str]:
    cmd = (command or "").strip()
    if not cmd:
        return None
    for pattern in _DANGEROUS_COMMAND_PATTERNS:
        if pattern.search(cmd):
            return "Command is blocked by Coding Mode safety policy."
    return None


def resolve_workspace_root(raw_workspace: str = "") -> str:
    requested = (raw_workspace or "").strip()
    resolved = vet_workspace(requested) if requested else None
    if resolved:
        return resolved
    default = os.environ.get("USSEUS_DEFAULT_WORKSPACE") or r"F:\LocalOdysseusTestWorkspace"
    resolved = vet_workspace(default)
    if resolved:
        return resolved
    raise HTTPException(400, "A valid workspace folder is required for Coding Mode.")


def _is_denied_path(path: Path) -> bool:
    parts = list(path.parts)
    lowered = [p.lower() for p in parts]
    name = path.name.lower()
    if name in _DENY_BASENAMES:
        return True
    if name.startswith(".env."):
        return True
    if path.suffix.lower() in _DENY_SUFFIXES:
        return True
    if _DENY_NAME_RE.search(path.name):
        return True
    return any(part in _DENY_DIRS for part in lowered)


def resolve_workspace_path(workspace_root: str, raw_path: str, *, must_exist: bool = False) -> str:
    if raw_path is None or not str(raw_path).strip():
        raise HTTPException(400, "path is required")
    root = Path(workspace_root).resolve()
    expanded = os.path.expanduser(str(raw_path).strip())
    candidate = Path(expanded) if os.path.isabs(expanded) else root / expanded
    if must_exist and not candidate.exists():
        raise HTTPException(404, "File not found")
    resolved = candidate.resolve(strict=False)
    try:
        common = os.path.commonpath([os.path.normcase(str(root)), os.path.normcase(str(resolved))])
    except ValueError:
        raise HTTPException(403, "Path is outside the workspace")
    if common != os.path.normcase(str(root)):
        raise HTTPException(403, "Path is outside the workspace")
    if _is_denied_path(resolved):
        raise HTTPException(403, "Path is blocked by Coding Mode denylist")
    return str(resolved)


def safe_display_path(path: str) -> str:
    try:
        return str(Path(path).resolve())
    except Exception:
        return str(path or "")
