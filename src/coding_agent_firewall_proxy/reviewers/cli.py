"""Metadata-only reviewer check, shared by the proxy and native harness setups."""
import argparse
import asyncio
import os

import httpx

from ..config import positive_float_from_env
from ..contracts import dumps
from ..supervisor import OllamaSupervisor, failure_reason, status_text


def main(argv):
    parser = argparse.ArgumentParser(prog="coding-agent-firewall reviewer")
    parser.add_argument("command", choices=("check",))
    parser.add_argument("--supervisor-url", default=os.getenv("SUPERVISOR_URL", "http://127.0.0.1:11434"))
    parser.add_argument("--supervisor-model", default=os.getenv("SUPERVISOR_MODEL", "gemma4:e4b"))
    parser.add_argument("--json", action="store_true", help="print bounded model/capability metadata as JSON")
    args = parser.parse_args(argv)

    async def check():
        async with httpx.AsyncClient() as client:
            reviewer = OllamaSupervisor(client, args.supervisor_url, args.supervisor_model,
                                        min(45, positive_float_from_env("SUPERVISOR_TIMEOUT_SECONDS", 120)))
            await reviewer.context_counter()
            return reviewer.deployment

    try:
        deployment = asyncio.run(check())
    except (ValueError, httpx.HTTPError) as error:
        deployment = {"mode": "unavailable", "status_reason": failure_reason(error), "metadata_verified": False}
    print(dumps(deployment) if args.json else status_text(deployment))
    if not args.json:
        print("Metadata only: no model loaded or generated output; judgment quality and native execution are not tested.")
    return 0 if deployment.get("metadata_verified") else 1
