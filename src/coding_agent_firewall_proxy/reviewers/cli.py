"""Metadata-only reviewer check, shared by the proxy and native harness setups."""

import argparse
import asyncio
import os

import httpx

from ..config import positive_float_from_env
from ..contracts import REVIEW_TIMEOUT_SECONDS, dumps
from ..supervisor import failure_reason, status_text
from .factory import add_arguments, create_reviewer, extra_settings
from .http import DIRECT


def main(argv):
    parser = argparse.ArgumentParser(prog="coding-agent-firewall reviewer")
    parser.add_argument("command", choices=("check",))
    parser.add_argument("--supervisor-url")
    parser.add_argument("--supervisor-model")
    parser.add_argument("--json", action="store_true", help="print bounded model/capability metadata as JSON")
    add_arguments(parser)
    args = parser.parse_args(argv)
    from ..settings import launch_defaults

    launch_defaults(args)
    if not args.json:
        from ..onboarding import ask_session_key

        ask_session_key(vars(args), os.environ)

    async def check():
        async with httpx.AsyncClient(mounts=DIRECT) as client:
            reviewer = create_reviewer(
                client,
                {
                    **extra_settings(args),
                    "supervisor_url": args.supervisor_url,
                    "supervisor_model": args.supervisor_model,
                    "review_timeout": min(
                        45, positive_float_from_env("SUPERVISOR_TIMEOUT_SECONDS", REVIEW_TIMEOUT_SECONDS)
                    ),
                },
            )
            await reviewer.context_counter()
            return reviewer.deployment

    try:
        deployment = asyncio.run(check())
    except (ValueError, httpx.HTTPError) as error:
        deployment = {"mode": "unavailable", "status_reason": failure_reason(error), "metadata_verified": False}
    if args.json:
        print(dumps(deployment))
    else:
        if args.supervisor_provider != "none":
            print(f"Model: {args.supervisor_model or 'gemma4:e4b'}")
        if deployment.get("endpoint"):
            print(f"Address: {deployment['endpoint']}")
        print(status_text(deployment))
        print("Nothing was sent to the model. To try a real check: coding-agent-firewall doctor --live")
    return 0 if deployment.get("metadata_verified") or deployment.get("configured") else 1
