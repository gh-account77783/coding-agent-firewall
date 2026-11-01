"""Private launcher child; bind an OS-assigned loopback port before readiness."""
from __future__ import annotations

import asyncio
import json
import socket

import uvicorn


async def serve():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(
            "coding_agent_firewall_proxy.middleware:app", host="127.0.0.1", port=0,
            access_log=False, log_level="warning", lifespan="on"))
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
