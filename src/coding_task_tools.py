"""Provider-neutral schemas for the restricted durable coding-task tool set.

These tools describe the Coding Task API surface.  They intentionally omit a
raw write primitive: model-proposed changes produce previews, and only a user
confirmation route applies them.
"""

from __future__ import annotations

from typing import Any, Dict, List


CODING_TASK_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_workspace_files",
            "description": "List one bounded page of files inside the task workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "cursor": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_workspace_text",
            "description": "Search workspace text with bounded paginated results.",
            "parameters": {
                "type": "object",
                "required": ["query"],
                "properties": {
                    "query": {"type": "string"},
                    "path": {"type": "string"},
                    "cursor": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_workspace_file",
            "description": "Read a bounded character range and return its file hash.",
            "parameters": {
                "type": "object",
                "required": ["path"],
                "properties": {
                    "path": {"type": "string"},
                    "offset": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200000},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_workspace_file",
            "description": "Return workspace-relative metadata and SHA-256 for one file.",
            "parameters": {
                "type": "object",
                "required": ["path"],
                "properties": {"path": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_file_preview",
            "description": "Create a modify/create preview. This never writes the file.",
            "parameters": {
                "type": "object",
                "required": ["path"],
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                    "replacements": {
                        "type": "array",
                        "maxItems": 50,
                        "items": {
                            "type": "object",
                            "required": ["old", "new"],
                            "properties": {
                                "old": {"type": "string"},
                                "new": {"type": "string"},
                                "replace_all": {"type": "boolean"},
                            },
                        },
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_pending_file_previews",
            "description": "List pending preview metadata without file contents.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_validation",
            "description": "Request validation; command execution still requires existing Shell grants.",
            "parameters": {
                "type": "object",
                "properties": {"summary": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "complete_coding_task",
            "description": "Explicitly complete a task only after all steps, previews, confirmed writes, and validation reporting are finished.",
            "parameters": {
                "type": "object",
                "required": ["summary"],
                "properties": {"summary": {"type": "string", "maxLength": 8000}},
            },
        },
    },
]


def coding_task_tool_schemas() -> List[Dict[str, Any]]:
    return [dict(schema) for schema in CODING_TASK_TOOL_SCHEMAS]
