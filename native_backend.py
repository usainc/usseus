"""Backend-only entrypoint for the experimental UsSeus native desktop shell.

This launcher intentionally does not open a browser or system tray. It is meant
to be started as a child process by the native shell and forces the conservative
local defaults before importing the FastAPI app.
"""

from __future__ import annotations

import os
from multiprocessing import freeze_support


def _apply_native_safe_defaults() -> tuple[str, int]:
    os.environ["APP_BIND"] = "127.0.0.1"
    os.environ.setdefault("APP_PORT", "7001")
    os.environ["AUTH_ENABLED"] = "true"
    os.environ["LOCALHOST_BYPASS"] = "false"
    os.environ["SHELL_ENABLED"] = "false"
    os.environ["ODYSSEUS_DISABLE_MCP"] = "true"

    bind_host = os.environ["APP_BIND"]
    try:
        bind_port = int(os.environ["APP_PORT"])
    except ValueError:
        bind_port = 7001
        os.environ["APP_PORT"] = "7001"
    return bind_host, bind_port


if __name__ == "__main__":
    freeze_support()
    bind_host, bind_port = _apply_native_safe_defaults()

    import uvicorn
    from app import app

    # Windowed PyInstaller/pythonw processes do not have stdout/stderr. Keep
    # Uvicorn from installing console handlers; application file logging stays
    # active through the existing app logger configuration.
    uvicorn.run(app, host=bind_host, port=bind_port, log_level="info", log_config=None)
