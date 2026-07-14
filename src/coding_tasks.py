"""Durable, bounded state machine for API-backed Coding Mode tasks.

The controller is provider-neutral: adapters report normalized stream events
and termination metadata.  It never owns provider credentials and never writes
workspace files directly; file changes continue to use Coding Mode previews.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, AsyncIterable, Callable, Dict, Iterable, Optional
from urllib.parse import urlsplit

from sqlalchemy import func

from core.database import CodingTask, CodingTaskEvent, CodingTaskToolRun, SessionLocal

MAX_AUTOMATIC_CONTINUATIONS = 3
MAX_TRANSIENT_RETRIES = 2
MAX_EVENTS_PER_TASK = 200
MAX_EVENT_PAYLOAD_CHARS = 4096
MAX_OBJECTIVE_CHARS = 12_000
MAX_SUMMARY_CHARS = 8_000
MAX_PLAN_STEPS = 32
MAX_TOOL_SUMMARY_CHARS = 4_000

ACTIVE_STATUSES = {"planning", "running", "continuing"}
TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
VALID_STATUSES = {
    "queued",
    "planning",
    "running",
    "waiting_for_confirmation",
    "continuing",
    "completed",
    "failed",
    "cancelled",
    "paused",
}

_SENSITIVE_KEY_RE = re.compile(
    r"(api[_-]?key|access[_-]?token|refresh[_-]?token|authorization|password|secret|cookie|\.env)",
    re.I,
)
_SECRET_VALUE_RE = re.compile(
    r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}|"
    r"((?:api[_-]?key|token|password|secret)\s*[:=]\s*)[^\s,;]+"
)
_ABSOLUTE_PATH_RE = re.compile(
    r"(?:/Users/|/home/|/Volumes/|[A-Za-z]:[\\/])[^\s\"']+"
)
_SAFE_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,79}$")


def utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def workspace_identity(workspace_root: str) -> str:
    normalized = str(workspace_root or "").replace("\\", "/").rstrip("/")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]


def sanitize_text(value: Any, *, limit: int, hide_paths: bool = False) -> str:
    text = str(value or "")
    text = _SECRET_VALUE_RE.sub(lambda m: f"{m.group(1) or m.group(2)}[redacted]", text)
    if hide_paths:
        text = _ABSOLUTE_PATH_RE.sub("[path]", text)
    return text[:limit]


def sanitize_error_code(value: Any, fallback: str = "task_error") -> str:
    candidate = str(value or "").strip().lower().replace(" ", "_")
    return candidate if _SAFE_CODE_RE.fullmatch(candidate) else fallback


def sanitize_provider_identifier(value: Any) -> str:
    """Keep provider identity while dropping credentials, query, and fragment."""
    raw = sanitize_text(value, limit=500)
    if "://" not in raw:
        return sanitize_text(raw, limit=160)
    try:
        parsed = urlsplit(raw)
        host = parsed.hostname or "provider"
        port = f":{parsed.port}" if parsed.port else ""
        path = (parsed.path or "").rstrip("/")
        return f"{parsed.scheme}://{host}{port}{path}"[:160]
    except (TypeError, ValueError):
        return "provider"


def sanitize_payload(value: Any, *, depth: int = 0) -> Any:
    """Return compact JSON-safe event/checkpoint data with secrets removed."""
    if depth > 5:
        return "[truncated]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return sanitize_text(value, limit=1000, hide_paths=True)
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        for key, item in list(value.items())[:40]:
            safe_key = sanitize_text(key, limit=80)
            if _SENSITIVE_KEY_RE.search(safe_key):
                out[safe_key] = "[redacted]"
            else:
                out[safe_key] = sanitize_payload(item, depth=depth + 1)
        return out
    if isinstance(value, (list, tuple, set)):
        return [sanitize_payload(item, depth=depth + 1) for item in list(value)[:50]]
    return sanitize_text(value, limit=500, hide_paths=True)


def _bounded_payload(value: Any) -> Dict[str, Any]:
    safe = sanitize_payload(value)
    if not isinstance(safe, dict):
        safe = {"value": safe}
    encoded = json.dumps(safe, ensure_ascii=False, separators=(",", ":"))
    if len(encoded) <= MAX_EVENT_PAYLOAD_CHARS:
        return safe
    return {
        "truncated": True,
        "summary": sanitize_text(encoded, limit=MAX_EVENT_PAYLOAD_CHARS - 64, hide_paths=True),
    }


def _normalize_plan(plan: Optional[Iterable[Any]]) -> list[dict[str, str]]:
    source = list(plan or [])[:MAX_PLAN_STEPS]
    if not source:
        source = [
            "Inspect relevant workspace files",
            "Prepare bounded implementation plan",
            "Create file previews",
            "Apply user-confirmed changes",
            "Record validation result",
            "Prepare final summary",
        ]
    result = []
    seen = set()
    for index, item in enumerate(source, start=1):
        if isinstance(item, dict):
            step_id = sanitize_error_code(item.get("id") or f"step-{index}", f"step-{index}")
            title = sanitize_text(item.get("title") or item.get("step") or step_id, limit=240)
        else:
            step_id = f"step-{index}"
            title = sanitize_text(item, limit=240)
        if step_id in seen:
            step_id = f"step-{index}"
        seen.add(step_id)
        result.append({"id": step_id, "title": title})
    return result


class CodingTaskService:
    def __init__(self, session_factory: Callable[[], Any] = SessionLocal):
        self._session_factory = session_factory
        self._lock = threading.RLock()

    @contextmanager
    def _db(self):
        with self._lock:
            db = self._session_factory()
            try:
                yield db
                db.commit()
            except Exception:
                db.rollback()
                raise
            finally:
                db.close()

    @staticmethod
    def owner_key(owner: Optional[str]) -> str:
        return sanitize_text(owner or "single-user", limit=160)

    def _owned(self, db, task_id: str, owner: Optional[str]) -> CodingTask:
        task = (
            db.query(CodingTask)
            .filter(CodingTask.id == task_id, CodingTask.owner == self.owner_key(owner))
            .first()
        )
        if task is None:
            raise LookupError("coding_task_not_found")
        return task

    def _event(self, db, task: CodingTask, event_type: str, payload: Any = None) -> None:
        event_type = sanitize_error_code(event_type, "task_event")
        count = db.query(CodingTaskEvent).filter(CodingTaskEvent.task_id == task.id).count()
        if count >= MAX_EVENTS_PER_TASK:
            remove_count = count - MAX_EVENTS_PER_TASK + 1
            oldest = (
                db.query(CodingTaskEvent)
                .filter(CodingTaskEvent.task_id == task.id)
                .order_by(CodingTaskEvent.sequence.asc())
                .limit(remove_count)
                .all()
            )
            for row in oldest:
                db.delete(row)
        sequence = (
            db.query(func.max(CodingTaskEvent.sequence))
            .filter(CodingTaskEvent.task_id == task.id)
            .scalar()
            or 0
        ) + 1
        db.add(
            CodingTaskEvent(
                id=uuid.uuid4().hex,
                task_id=task.id,
                sequence=sequence,
                event_type=event_type,
                payload=_bounded_payload(payload or {}),
            )
        )

    def _checkpoint(self, task: CodingTask, stage: str, extra: Optional[dict] = None) -> None:
        previous = dict(task.last_checkpoint or {})
        payload = {
            "stage": sanitize_error_code(stage, "checkpoint"),
            "completed_step_ids": list(task.completed_steps or [])[:MAX_PLAN_STEPS],
            "pending_step_ids": list(task.pending_steps or [])[:MAX_PLAN_STEPS],
            "current_step": task.current_step,
            "continuation_count": int(task.continuation_count or 0),
            "retry_count": int(task.retry_count or 0),
            "last_provider_finish_reason": task.last_provider_finish_reason,
            "waiting_for_confirmation": bool(task.waiting_for_confirmation),
            "updated_at": utcnow_naive().isoformat(),
        }
        # Preserve compact resume-critical state across unrelated checkpoints.
        # Callers can explicitly replace a value (including with an empty list)
        # through ``extra`` after a confirmation or rejection.
        for key in ("pending_previews", "applied_paths", "relevant_files", "tool_results"):
            if key in previous:
                payload[key] = previous[key]
        if extra:
            payload.update(sanitize_payload(extra))
        task.last_checkpoint = _bounded_payload(payload)
        task.updated_at = utcnow_naive()

    def create_task(
        self,
        *,
        owner: Optional[str],
        session_id: str,
        workspace_root: str,
        objective: str,
        coding_mode_session: Optional[str] = None,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        plan: Optional[Iterable[Any]] = None,
    ) -> Dict[str, Any]:
        objective = sanitize_text(objective, limit=MAX_OBJECTIVE_CHARS)
        if not objective.strip():
            raise ValueError("objective_required")
        session_id = sanitize_text(session_id, limit=128)
        if not session_id:
            raise ValueError("session_required")
        steps = _normalize_plan(plan)
        task = CodingTask(
            id=uuid.uuid4().hex,
            owner=self.owner_key(owner),
            session_id=session_id,
            coding_mode_session=sanitize_text(coding_mode_session or session_id, limit=128),
            workspace_root=str(workspace_root),
            workspace_identity=workspace_identity(workspace_root),
            objective=objective,
            provider=sanitize_provider_identifier(provider) or None,
            model=sanitize_text(model, limit=200) or None,
            status="planning",
            current_step=steps[0]["id"] if steps else None,
            plan=steps,
            completed_steps=[],
            pending_steps=[step["id"] for step in steps],
            continuation_count=0,
            retry_count=0,
            waiting_for_confirmation=False,
            cancellation_requested=False,
            validation_state={"status": "not_requested"},
        )
        self._checkpoint(task, "plan_created")
        with self._db() as db:
            db.add(task)
            db.flush()
            self._event(db, task, "task_created", {"status": task.status, "step_count": len(steps)})
            result = self._serialize(task)
        return result

    def _serialize(self, task: CodingTask) -> Dict[str, Any]:
        return {
            "id": task.id,
            "session_id": task.session_id,
            "coding_mode_session": task.coding_mode_session,
            "workspace_identity": task.workspace_identity,
            "objective": task.objective,
            "provider": task.provider,
            "model": task.model,
            "status": task.status,
            "current_step": task.current_step,
            "plan": list(task.plan or []),
            "completed_steps": list(task.completed_steps or []),
            "pending_steps": list(task.pending_steps or []),
            "continuation_count": int(task.continuation_count or 0),
            "retry_count": int(task.retry_count or 0),
            "last_provider_finish_reason": task.last_provider_finish_reason,
            "last_checkpoint": dict(task.last_checkpoint or {}),
            "waiting_for_confirmation": bool(task.waiting_for_confirmation),
            "cancellation_requested": bool(task.cancellation_requested),
            "validation_state": dict(task.validation_state or {}),
            "error_code": task.sanitized_error_code,
            "final_summary": task.final_summary,
            "created_at": task.created_at.isoformat() if task.created_at else None,
            "updated_at": task.updated_at.isoformat() if task.updated_at else None,
        }

    def get_task(self, task_id: str, owner: Optional[str]) -> Dict[str, Any]:
        with self._db() as db:
            return self._serialize(self._owned(db, task_id, owner))

    def get_workspace_root(self, task_id: str, owner: Optional[str]) -> str:
        with self._db() as db:
            return str(self._owned(db, task_id, owner).workspace_root)

    def list_tasks(self, owner: Optional[str], *, limit: int = 50) -> list[Dict[str, Any]]:
        with self._db() as db:
            rows = (
                db.query(CodingTask)
                .filter(CodingTask.owner == self.owner_key(owner))
                .order_by(CodingTask.updated_at.desc())
                .limit(max(1, min(int(limit), 100)))
                .all()
            )
            return [self._serialize(row) for row in rows]

    def list_events(
        self, task_id: str, owner: Optional[str], *, after: int = 0, limit: int = 100
    ) -> list[dict[str, Any]]:
        with self._db() as db:
            task = self._owned(db, task_id, owner)
            rows = (
                db.query(CodingTaskEvent)
                .filter(CodingTaskEvent.task_id == task.id, CodingTaskEvent.sequence > max(0, after))
                .order_by(CodingTaskEvent.sequence.asc())
                .limit(max(1, min(int(limit), 100)))
                .all()
            )
            return [
                {
                    "sequence": row.sequence,
                    "type": row.event_type,
                    "payload": row.payload or {},
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                }
                for row in rows
            ]

    def complete_step(self, task_id: str, owner: Optional[str], step_id: str) -> Dict[str, Any]:
        step_id = sanitize_error_code(step_id, "step")
        with self._db() as db:
            task = self._owned(db, task_id, owner)
            if task.status in TERMINAL_STATUSES:
                return self._serialize(task)
            pending = list(task.pending_steps or [])
            completed = list(task.completed_steps or [])
            if step_id in pending:
                pending.remove(step_id)
                if step_id not in completed:
                    completed.append(step_id)
            task.pending_steps = pending
            task.completed_steps = completed
            task.current_step = pending[0] if pending else None
            task.status = "running" if pending else "paused"
            self._checkpoint(task, "step_completed", {"step_id": step_id})
            self._event(db, task, "step_completed", {"step_id": step_id})
            return self._serialize(task)

    def mark_preview(
        self, task_id: str, owner: Optional[str], preview: Dict[str, Any]
    ) -> Dict[str, Any]:
        safe_preview = {
            "preview_id": sanitize_text(preview.get("preview_id"), limit=160),
            "path": sanitize_text(preview.get("path"), limit=500, hide_paths=True),
            "operation": sanitize_error_code(preview.get("operation"), "modify"),
            "base_hash": sanitize_text(preview.get("base_hash"), limit=80),
            "new_hash": sanitize_text(preview.get("new_hash"), limit=80),
            "expires_at": preview.get("expires_at"),
        }
        with self._db() as db:
            task = self._owned(db, task_id, owner)
            if task.cancellation_requested or task.status == "cancelled":
                raise ValueError("task_cancelled")
            if task.status in TERMINAL_STATUSES:
                raise ValueError("task_not_active")
            current = dict(task.last_checkpoint or {})
            pending = list(current.get("pending_previews") or [])
            pending = [item for item in pending if item.get("preview_id") != safe_preview["preview_id"]]
            pending.append(safe_preview)
            task.waiting_for_confirmation = True
            task.status = "waiting_for_confirmation"
            self._checkpoint(task, "preview_created", {"pending_previews": pending[:20]})
            self._event(db, task, "preview_created", safe_preview)
            return self._serialize(task)

    def mark_confirmed(
        self, task_id: str, owner: Optional[str], preview_ids: Iterable[str], paths: Iterable[str]
    ) -> Dict[str, Any]:
        ids = {str(item) for item in preview_ids}
        with self._db() as db:
            task = self._owned(db, task_id, owner)
            checkpoint = dict(task.last_checkpoint or {})
            remaining = [
                item for item in list(checkpoint.get("pending_previews") or [])
                if item.get("preview_id") not in ids
            ]
            task.waiting_for_confirmation = bool(remaining)
            task.status = "waiting_for_confirmation" if remaining else "running"
            self._checkpoint(
                task,
                "write_applied",
                {
                    "pending_previews": remaining,
                    "applied_paths": [sanitize_text(p, limit=500, hide_paths=True) for p in list(paths)[:20]],
                },
            )
            self._event(db, task, "write_applied", {"paths": list(paths)[:20]})
            return self._serialize(task)

    def reject_previews(
        self, task_id: str, owner: Optional[str], preview_ids: Iterable[str]
    ) -> Dict[str, Any]:
        ids = {str(item) for item in preview_ids}
        with self._db() as db:
            task = self._owned(db, task_id, owner)
            checkpoint = dict(task.last_checkpoint or {})
            remaining = [
                item for item in list(checkpoint.get("pending_previews") or [])
                if item.get("preview_id") not in ids
            ]
            task.waiting_for_confirmation = bool(remaining)
            task.status = "waiting_for_confirmation" if remaining else "paused"
            self._checkpoint(task, "previews_rejected", {"pending_previews": remaining})
            self._event(db, task, "previews_rejected", {"count": len(ids)})
            return self._serialize(task)

    def record_validation(
        self, task_id: str, owner: Optional[str], *, status: str, summary: str = ""
    ) -> Dict[str, Any]:
        safe_status = sanitize_error_code(status, "unknown")
        with self._db() as db:
            task = self._owned(db, task_id, owner)
            task.validation_state = {
                "status": safe_status,
                "summary": sanitize_text(summary, limit=MAX_TOOL_SUMMARY_CHARS, hide_paths=True),
            }
            self._checkpoint(task, "validation_recorded")
            self._event(db, task, "validation_recorded", task.validation_state)
            return self._serialize(task)

    def before_tool(
        self,
        task_id: str,
        owner: Optional[str],
        *,
        tool_name: str,
        execution_id: str,
        arguments_complete: bool = True,
    ) -> Dict[str, Any]:
        key = f"{task_id}:{sanitize_text(execution_id, limit=160)}"
        with self._db() as db:
            task = self._owned(db, task_id, owner)
            if task.cancellation_requested or task.status == "cancelled":
                raise ValueError("task_cancelled")
            existing = db.query(CodingTaskToolRun).filter_by(idempotency_key=key).first()
            if existing:
                return {
                    "execute": existing.status not in {"succeeded", "pending", "interrupted"},
                    "status": existing.status,
                    "result": existing.result_summary or {},
                }
            if not arguments_complete:
                self._checkpoint(task, "tool_arguments_incomplete", {"tool": tool_name})
                self._event(db, task, "tool_arguments_incomplete", {"tool": tool_name})
                return {"execute": False, "status": "incomplete_arguments", "result": {}}
            run = CodingTaskToolRun(
                id=uuid.uuid4().hex,
                task_id=task.id,
                owner=task.owner,
                tool_name=sanitize_error_code(tool_name, "unknown_tool"),
                idempotency_key=key,
                status="pending",
                result_summary={},
            )
            db.add(run)
            self._checkpoint(task, "before_tool_execution", {"tool": run.tool_name})
            self._event(db, task, "tool_started", {"tool": run.tool_name})
            return {"execute": True, "status": "pending", "result": {}}

    def after_tool(
        self,
        task_id: str,
        owner: Optional[str],
        *,
        execution_id: str,
        result: Any = None,
        error_code: Optional[str] = None,
    ) -> Dict[str, Any]:
        key = f"{task_id}:{sanitize_text(execution_id, limit=160)}"
        with self._db() as db:
            task = self._owned(db, task_id, owner)
            run = db.query(CodingTaskToolRun).filter_by(idempotency_key=key).first()
            if run is None:
                raise LookupError("tool_execution_not_found")
            run.result_summary = _bounded_payload(result or {})
            if error_code:
                run.status = "failed"
                run.sanitized_error_code = sanitize_error_code(error_code)
            else:
                run.status = "succeeded"
            self._checkpoint(task, "after_tool_execution", {"tool": run.tool_name, "status": run.status})
            self._event(db, task, "tool_finished", {"tool": run.tool_name, "status": run.status})
            return {"status": run.status, "result": run.result_summary}

    def record_provider_outcome(
        self,
        task_id: str,
        owner: Optional[str],
        *,
        finish_reason: Optional[str] = None,
        explicit_completion: bool = False,
        stream_closed: bool = False,
        transport_error: Optional[str] = None,
        incomplete_tool_call: bool = False,
        completion_summary: Optional[str] = None,
    ) -> Dict[str, Any]:
        normalized = sanitize_error_code(
            finish_reason or transport_error or ("unexpected_eof" if stream_closed else "stream_ended"),
            "stream_ended",
        )
        with self._db() as db:
            task = self._owned(db, task_id, owner)
            task.last_provider_finish_reason = normalized
            if task.cancellation_requested or task.status == "cancelled":
                task.status = "cancelled"
                self._checkpoint(task, "cancelled")
                return self._serialize(task)
            if task.waiting_for_confirmation:
                task.status = "waiting_for_confirmation"
                self._checkpoint(task, "waiting_for_confirmation")
                return self._serialize(task)
            if explicit_completion:
                validation_status = (task.validation_state or {}).get("status")
                summary = sanitize_text(completion_summary, limit=MAX_SUMMARY_CHARS, hide_paths=True)
                if task.pending_steps:
                    task.status = "paused"
                    task.sanitized_error_code = "completion_with_pending_steps"
                    self._checkpoint(task, "completion_rejected")
                    self._event(db, task, "completion_rejected", {"pending_steps": task.pending_steps})
                elif validation_status not in {
                    "passed", "failed", "skipped", "limitations_reported", "not_required"
                }:
                    task.status = "paused"
                    task.sanitized_error_code = "validation_not_reported"
                    self._checkpoint(task, "completion_rejected")
                    self._event(db, task, "completion_rejected", {"reason": "validation_not_reported"})
                elif not summary:
                    task.status = "paused"
                    task.sanitized_error_code = "final_summary_required"
                    self._checkpoint(task, "completion_rejected")
                    self._event(db, task, "completion_rejected", {"reason": "final_summary_required"})
                else:
                    task.final_summary = summary
                    task.status = "completed"
                    task.sanitized_error_code = None
                    self._checkpoint(task, "before_final_completion")
                    self._event(db, task, "task_completed", {})
                return self._serialize(task)

            resumable_reason = normalized in {
                "length",
                "max_tokens",
                "max_output_tokens",
                "unexpected_eof",
                "stream_ended",
                "timeout",
                "read_timeout",
                "network_error",
                "transport_error",
                "incomplete_tool_call",
                "stop",
                "end_turn",
                "tool_calls",
                "completed",
                "stop_sequence",
            }
            if incomplete_tool_call:
                normalized = "incomplete_tool_call"
                task.last_provider_finish_reason = normalized
                resumable_reason = True

            if transport_error:
                if task.retry_count < MAX_TRANSIENT_RETRIES:
                    task.retry_count += 1
                    task.status = "continuing"
                    delay = min(2 ** (task.retry_count - 1), 4)
                    self._checkpoint(task, "before_transport_retry", {"backoff_seconds": delay})
                    self._event(db, task, "transport_retry_scheduled", {"attempt": task.retry_count, "backoff_seconds": delay})
                    return self._serialize(task)
                task.status = "paused"
                task.sanitized_error_code = "transport_retry_limit"
                self._checkpoint(task, "transport_retry_limit")
                self._event(db, task, "continuation_limit_reached", {"reason": normalized})
                return self._serialize(task)

            if resumable_reason and task.continuation_count < MAX_AUTOMATIC_CONTINUATIONS:
                task.continuation_count += 1
                task.status = "continuing"
                task.retry_count = 0
                self._checkpoint(task, "before_model_continuation", {"reason": normalized})
                self._event(db, task, "continuation_scheduled", {"attempt": task.continuation_count, "reason": normalized})
                return self._serialize(task)

            task.status = "paused" if resumable_reason else "failed"
            task.sanitized_error_code = "continuation_limit" if resumable_reason else "non_retryable_provider_failure"
            self._checkpoint(task, "continuation_stopped", {"reason": normalized})
            self._event(db, task, "continuation_limit_reached", {"reason": normalized})
            return self._serialize(task)

    def continuation_state(self, task_id: str, owner: Optional[str]) -> Dict[str, Any]:
        with self._db() as db:
            task = self._owned(db, task_id, owner)
            recent_runs = (
                db.query(CodingTaskToolRun)
                .filter(
                    CodingTaskToolRun.task_id == task.id,
                    CodingTaskToolRun.status.in_(("succeeded", "failed", "interrupted")),
                )
                .order_by(CodingTaskToolRun.updated_at.desc())
                .limit(8)
                .all()
            )
            state = {
                "task_id": task.id,
                "objective": sanitize_text(task.objective, limit=3000),
                "completed_steps": list(task.completed_steps or [])[:MAX_PLAN_STEPS],
                "current_pending_step": (task.pending_steps or [None])[0],
                "pending_steps": list(task.pending_steps or [])[:MAX_PLAN_STEPS],
                "checkpoint": dict(task.last_checkpoint or {}),
                "last_finish_reason": task.last_provider_finish_reason,
                "continuation_count": int(task.continuation_count or 0),
                "recent_tool_results": [
                    {
                        "tool": run.tool_name,
                        "status": run.status,
                        "result": run.result_summary or {},
                    }
                    for run in reversed(recent_runs)
                ],
                "instruction": "Resume from this checkpoint. Do not repeat completed tool operations or consume a preview twice.",
            }
            return _bounded_payload(state)

    def resume(self, task_id: str, owner: Optional[str]) -> Dict[str, Any]:
        with self._db() as db:
            task = self._owned(db, task_id, owner)
            if task.status == "cancelled" or task.cancellation_requested:
                raise ValueError("task_cancelled")
            if task.waiting_for_confirmation:
                task.status = "waiting_for_confirmation"
            elif task.status != "completed":
                previous_error = task.sanitized_error_code
                task.status = "continuing"
                task.sanitized_error_code = None
                # A user can deliberately start a fresh bounded cycle after a
                # limit is reached. Ordinary pause/restart recovery preserves
                # counters so the persisted progress display remains honest.
                if previous_error in {"continuation_limit", "transport_retry_limit"}:
                    task.retry_count = 0
                    task.continuation_count = 0
            self._checkpoint(task, "manual_resume")
            self._event(db, task, "task_resumed", {})
            return self._serialize(task)

    def rebind_coding_session(
        self, task_id: str, owner: Optional[str], coding_mode_session: str
    ) -> Dict[str, Any]:
        session_id = sanitize_text(coding_mode_session, limit=128)
        if not session_id:
            raise ValueError("session_required")
        with self._db() as db:
            task = self._owned(db, task_id, owner)
            if task.status == "completed" or task.status == "cancelled":
                raise ValueError("task_not_resumable")
            task.coding_mode_session = session_id
            self._checkpoint(task, "coding_session_rebound")
            self._event(db, task, "coding_session_rebound", {})
            return self._serialize(task)

    def pause(self, task_id: str, owner: Optional[str]) -> Dict[str, Any]:
        with self._db() as db:
            task = self._owned(db, task_id, owner)
            if task.status not in TERMINAL_STATUSES:
                task.status = "paused"
                self._checkpoint(task, "user_paused")
                self._event(db, task, "task_paused", {})
            return self._serialize(task)

    def cancel(self, task_id: str, owner: Optional[str]) -> Dict[str, Any]:
        with self._db() as db:
            task = self._owned(db, task_id, owner)
            task.cancellation_requested = True
            task.waiting_for_confirmation = False
            task.status = "cancelled"
            self._checkpoint(task, "user_cancelled")
            self._event(db, task, "task_cancelled", {})
            return self._serialize(task)

    def complete(self, task_id: str, owner: Optional[str], summary: str) -> Dict[str, Any]:
        with self._db() as db:
            task = self._owned(db, task_id, owner)
            if task.cancellation_requested or task.status == "cancelled":
                raise ValueError("task_cancelled")
            if task.waiting_for_confirmation:
                raise ValueError("waiting_for_confirmation")
            if task.pending_steps:
                raise ValueError("pending_steps_remain")
            validation_status = (task.validation_state or {}).get("status")
            if validation_status not in {
                "passed", "failed", "skipped", "limitations_reported", "not_required"
            }:
                raise ValueError("validation_not_reported")
            task.final_summary = sanitize_text(summary, limit=MAX_SUMMARY_CHARS, hide_paths=True)
            if not task.final_summary:
                raise ValueError("final_summary_required")
            task.status = "completed"
            task.sanitized_error_code = None
            self._checkpoint(task, "before_final_completion")
            self._event(db, task, "task_completed", {"has_summary": bool(task.final_summary)})
            return self._serialize(task)

    def recover_interrupted(self, *, reason: str = "backend_restart") -> int:
        count = 0
        with self._db() as db:
            tasks = db.query(CodingTask).filter(CodingTask.status.in_(ACTIVE_STATUSES)).all()
            for task in tasks:
                task.status = "paused"
                task.sanitized_error_code = sanitize_error_code(reason, "backend_restart")
                self._checkpoint(task, "restart_recovery", {"reason": reason})
                self._event(db, task, "task_paused", {"reason": reason})
                count += 1
            pending_runs = db.query(CodingTaskToolRun).filter(CodingTaskToolRun.status == "pending").all()
            for run in pending_runs:
                run.status = "interrupted"
                run.sanitized_error_code = "tool_execution_interrupted"
        return count


def assess_provider_events(events: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """Normalize provider-specific stream metadata without assuming OpenAI."""
    finish_reason = None
    explicit_completion = False
    stream_closed = True
    transport_error = None
    incomplete_tool_call = False
    completion_summary = None
    for event in events:
        if not isinstance(event, dict):
            continue
        event_type = str(event.get("type") or "")
        if event_type in {"finish", "message_stop", "response.completed", "done"}:
            finish_reason = event.get("finish_reason") or event.get("stop_reason") or "stop"
            stream_closed = False
        elif event_type in {"transport_error", "timeout", "network_error"}:
            transport_error = event_type
        elif event_type == "tool_call":
            name = event.get("name")
            arguments = event.get("arguments")
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except json.JSONDecodeError:
                    incomplete_tool_call = True
                    continue
            if name == "complete_coding_task" and isinstance(arguments, dict):
                explicit_completion = True
                completion_summary = sanitize_text(
                    arguments.get("summary"), limit=MAX_SUMMARY_CHARS, hide_paths=True
                )
    return {
        "finish_reason": finish_reason,
        "explicit_completion": explicit_completion,
        "stream_closed": stream_closed,
        "transport_error": transport_error,
        "incomplete_tool_call": incomplete_tool_call,
        "completion_summary": completion_summary,
    }


async def run_bounded_continuations(
    service: CodingTaskService,
    task_id: str,
    owner: Optional[str],
    stream_factory: Callable[[Dict[str, Any]], AsyncIterable[Dict[str, Any]]],
) -> Dict[str, Any]:
    """Drive a provider adapter until completion, approval wait, or a hard cap.

    ``stream_factory`` receives only the compact continuation state. Tool
    execution remains external and must use the idempotency ledger plus Coding
    Mode preview/confirmation services.
    """
    while True:
        task = service.get_task(task_id, owner)
        if task["status"] in TERMINAL_STATUSES or task["waiting_for_confirmation"]:
            return task
        events = []
        try:
            async for event in stream_factory(service.continuation_state(task_id, owner)):
                events.append(event)
        except (TimeoutError, ConnectionError, OSError):
            outcome = service.record_provider_outcome(
                task_id, owner, transport_error="transport_error"
            )
        else:
            outcome = service.record_provider_outcome(task_id, owner, **assess_provider_events(events))
        if outcome["status"] != "continuing":
            return outcome
        delay = min(2 ** max(0, outcome["retry_count"] - 1), 4) if outcome["retry_count"] else 0
        if delay:
            await asyncio.sleep(delay)


_default_service: Optional[CodingTaskService] = None


def get_coding_task_service() -> CodingTaskService:
    global _default_service
    if _default_service is None:
        _default_service = CodingTaskService()
    return _default_service
