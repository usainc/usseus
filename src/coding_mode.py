"""Session-scoped Coding Mode permission helpers."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import HTTPException, Request

from src.auth_helpers import effective_user
from src.tool_execution import vet_workspace
from src.tool_security import is_shell_enabled

CODING_SESSION_HEADER = "X-Coding-Mode-Session"
CODING_SESSION_FIELD = "coding_mode_session"
GRANT_TTL_SECONDS = 60 * 60

_GRANTS: Dict[str, Dict[str, Any]] = {}
_SHELL_GRANTS: Dict[str, Dict[str, Any]] = {}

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
    for key, grant in list(_SHELL_GRANTS.items()):
        if grant.get("expires_at", 0) <= now:
            _SHELL_GRANTS.pop(key, None)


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
