# Durable Coding Tasks

UsSeus Coding Tasks extend Coding Mode with a persisted, bounded workflow for
API-backed coding agents. They do not bypass the existing file or Shell
permissions. UsSeus remains licensed under AGPL-3.0-or-later and is based on
Odysseus.

## State and recovery

Each owner-scoped task stores a compact objective, chat session identity,
Coding Mode grant identity, normalized workspace reference, provider/model
labels without credentials, plan state, continuation counters, validation
state, sanitized errors, and a minimal checkpoint. Events are sanitized,
size-bounded, and capped at 200 rows per task. Tool execution IDs are persisted
so a successful or interrupted operation is never blindly replayed.

Provider completion requires the structured `complete_coding_task` action, no
pending plan steps or previews, a reported validation result (including an
explicitly reported limitation), and a final summary. A normal provider EOF is
not enough to complete a task.

Token limits, unexplained EOF, incomplete tool arguments, timeouts, and
transport interruptions can resume from a compact checkpoint. Automatic model
continuations are capped at three; transient transport retries are capped at
two with bounded exponential backoff. User cancellation and pending file
confirmation always stop automatic continuation.

On shutdown or restart, active tasks become paused and pending tool executions
become interrupted. The user can re-enable Coding Mode and explicitly resume;
the durable task may then bind to the new Coding Mode session. It does not
re-execute the interrupted tool call automatically.

## Safe file tools

The task tool set is intentionally narrow:

- bounded, paginated workspace listing and search;
- bounded file-range reads;
- file metadata and SHA-256 inspection;
- exact-replacement or full-content preview requests;
- pending-preview inspection;
- validation requests subject to the existing Shell boundary;
- explicit task completion.

There is no raw `write_file`, `bash`, or `python` task tool. Every create or
modify operation produces a preview bound to the authenticated owner, Coding
Mode session, task, workspace, relative path, proposed content, and expiry.
Confirmation recalculates the base file hash and rejects stale previews instead
of overwriting newer user changes.

Confirmed multi-file changes are prepared as same-filesystem temporary files,
flushed, and atomically replaced. Existing permissions are preserved. If a
replacement fails midway, already applied targets are rolled back and temporary
files are removed.

## API

Owner-scoped routes live under `/api/coding/tasks`. They cover creation,
status/events, pause/resume/cancel, step and validation checkpoints, provider
outcomes, file inspection/search, preview creation/rejection, atomic
confirmation, and explicit completion. Browser-mutating routes use the same
cross-site checks as Coding Mode and Shell routes. Every task/file route checks
the authenticated owner and current Coding Mode grant.

Command validation is optional. File-only tasks remain usable with
`SHELL_ENABLED=false`; when Shell is unavailable, validation should be recorded
as skipped or limitations-reported rather than treating the successful file
edit as a failure. If command validation is requested, the existing Shell
master switch, per-session Shell grant, command policy, and output limits still
apply.
