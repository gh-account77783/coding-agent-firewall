"""Private launcher child; bind an OS-assigned loopback port before readiness."""
from __future__ import annotations

import asyncio
import json
import logging
import socket
from pathlib import Path

import uvicorn

from ...state import state_path


class GatewayAccessFilter(logging.Filter):
    """Omit internal health polling and query values from access logs."""

    def filter(self, record):
        if record.name == "uvicorn.access" and isinstance(record.args, tuple) and len(record.args) == 5:
            client, method, target, version, code = record.args
            path = target.split("?", 1)[0]
            if path == "/firewall/status":
                return False
            record.args = (client, method, path, version, code)
        return True


def backend_log_config(path: Path):
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"backend": {"format": "%(asctime)s %(levelname)s %(message)s"}},
        "filters": {"access": {"()": GatewayAccessFilter}},
        "handlers": {"backend": {
            "class": "logging.handlers.RotatingFileHandler", "filename": str(path),
            "encoding": "utf-8", "maxBytes": 5 * 1024 * 1024, "backupCount": 2,
            "formatter": "backend", "filters": ["access"],
        }},
        "loggers": {
            "uvicorn": {"handlers": ["backend"], "level": "INFO", "propagate": False},
            "uvicorn.error": {"handlers": [], "level": "INFO", "propagate": True},
            "uvicorn.access": {"handlers": ["backend"], "level": "INFO", "propagate": False},
        },
    }


async def serve():
    log_path = state_path().with_name("backend.log")
    log_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(
            "coding_agent_firewall_proxy.middleware:app", host="127.0.0.1", port=0,
            access_log=True, log_level="info", log_config=backend_log_config(log_path), lifespan="on"))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("Firewall child stopped before startup.")
                await asyncio.sleep(.02)
            print(json.dumps({"port": listener.getsockname()[1]}), flush=True)
            await task
        finally:
            server.should_exit = True
            if not task.done():
                await task


if __name__ == "__main__":
    asyncio.run(serve())
