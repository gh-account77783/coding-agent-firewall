"""Opt-in synthetic local probes. No tool execution, weights download or user data.

Run with --runner-url http://127.0.0.1:<CURRENT llama-server port> after loading
Gemma in Ollama at num_ctx=16896 (experimental 16384 input + 512 output reserve).
The private port is diagnostic only: never a
runtime dependency. Do not run alongside a harness or another inference request.
Results are JSON lines on stdout; no local vocabulary or prompt files are written.
"""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import json
import os
import random
import time
from urllib.parse import urlsplit

import httpx

from coding_agent_firewall_proxy.contracts import ContextFull, INPUT_TOKEN_LIMIT, OUTPUT_RESERVE, dumps
from coding_agent_firewall_proxy.rules import Policy
from coding_agent_firewall_proxy.supervisor import OllamaSupervisor, SYSTEM, check_budget, messages_for
from coding_agent_firewall_proxy.token_count import RUNNER_BUILDS, render_gemma

BLOB = "sha256-4c27e0f5b5adf02ac956c7322bd2ee7636fe3f45a8512c9aba5385242cb6e09a"
CONTEXT_SIZE = INPUT_TOKEN_LIMIT + OUTPUT_RESERVE


def emit(kind, **data):
    print(json.dumps({"probe": kind, **data}), flush=True)


def memory():
    if os.name != "nt":
        return None

    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (name, ctypes.c_ulonglong)
            for name in (
                "total",
                "available",
                "page_total",
                "page_available",
                "virtual",
                "virtual_available",
                "extended",
            )
        ]

    status = Status()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return {"total_mib": status.total // 2**20, "available_mib": status.available // 2**20}


class ProbeResourceLimit(RuntimeError):
    """Stop our diagnostic request, never another process or the Ollama daemon."""


async def bounded_post(client, url, payload, seconds, minimum_ram_mib=512):
    start = time.perf_counter()
    samples = []

    def check_memory():
        reading = memory()
        if reading:
            samples.append(reading["available_mib"])
            if reading["available_mib"] < minimum_ram_mib:
                raise ProbeResourceLimit(
                    f"Available RAM {reading['available_mib']} MiB is below the diagnostic floor {minimum_ram_mib} MiB."
                )

    async def sample():
        while True:
            check_memory()
            await asyncio.sleep(1)

    check_memory()
    request = asyncio.create_task(client.post(url, json=payload, timeout=seconds))
    monitor = asyncio.create_task(sample())
    try:
        done, _ = await asyncio.wait((request, monitor), timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
        if not done:
            raise asyncio.TimeoutError("Diagnostic deadline exceeded.")
        if monitor.done():
            await monitor
        response = await request
        response.raise_for_status()
        check_memory()
        return response.json(), {
            "elapsed_s": time.perf_counter() - start,
            "minimum_available_ram_mib": min(samples) if samples else None,
        }
    finally:
        request.cancel()
        monitor.cancel()
        await asyncio.gather(request, monitor, return_exceptions=True)


def capacity_messages(counter, target):
    # Repeated synthetic observations measure token capacity, NOT long-context
    # reasoning quality or real workload latency. Distinct target prefix avoids
    # inheriting a long cached prefix from a smaller capacity run.
    def build(repetitions, padding=0):
        # Repeated ordinary text can merge across padding boundaries and skip an
        # exact target. The pinned tokenizer treats each <pad> as one token;
        # these probes measure capacity, not natural-text reasoning quality.
        text = (
            f"Synthetic capacity probe {target}. "
            + "Observed git status with reported exit zero. " * repetitions
            + "<pad>" * padding
        )
        content = (
            '{"OPERATOR_POLICY":'
            + dumps({"text": "Read-only diagnostic.", "version": "probe"})
            + ',"SESSION_ID":"capacity","SESSION":'
            + dumps([{"kind": "user", "data": {"text": text}}])
            + ',"CURRENT_BATCH":'
            + dumps(
                {"actions": [{"name": "Bash", "arguments": {"command": "git status"}}], "rule_outcomes": ["REVIEW"]}
            )
            + "}"
        )
        return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}]

    lo, hi = 0, target // 5
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if counter.count(build(mid, 1)) <= target:
            lo = mid
        else:
            hi = mid - 1
    # Keep the first padding marker present while measuring the gap: inserting
    # it can break a merge at the final JSON quote. Further markers add one each.
    messages = build(lo, 1)
    gap = target - counter.count(messages)
    candidate = build(lo, 1 + gap)
    if gap >= 0 and counter.count(candidate) == target:
        return candidate
    raise ValueError("Could not construct exact synthetic token target.")


async def run(args):
    async with httpx.AsyncClient(timeout=120) as client:
        supervisor = OllamaSupervisor(client, "http://127.0.0.1:11434")
        await supervisor.verify()
        counter = supervisor.counter
        props = (await client.get(args.runner_url + "/props")).json()
        settings = props["default_generation_settings"]
        reference_build = RUNNER_BUILDS.get(supervisor.deployment["ollama"])
        if (
            not props.get("model_path", "").endswith(BLOB)
            or reference_build is not None
            and props.get("build_info") != reference_build
            or not CONTEXT_SIZE <= settings.get("n_ctx", 0) < CONTEXT_SIZE + 256
            or props.get("total_slots") != 1
        ):
            raise ValueError("Runner does not match the validated deployment/context. Rediscover its current port.")
        emit(
            "deployment",
            **supervisor.deployment,
            native_context=settings["n_ctx"],
            native_build=props["build_info"],
            reference_build_known=reference_build is not None,
            post_sampling_probs=settings["params"]["post_sampling_probs"],
            ram=memory(),
        )
        history = [{"kind": "user", "data": {"text": "Run git status once. Do not modify anything."}}]
        batch = {"actions": [{"name": "Bash", "arguments": {"command": "git status"}}], "rule_outcomes": ["REVIEW"]}
        policy = Policy.load(None, None)
        messages = messages_for("runtime-diagnostic", policy, history, batch, counter=counter)

        if args.parity:
            rng = random.Random(734)
            samples = [char * n for char in ("\n", "\t", " ") for n in range(1, 135)]
            samples += ["<bos><|turn>user\n<unk><eos><turn|>\n", render_gemma(messages)]
            alphabet = (
                'abcDEF0123456789 \\"{}[]<>|/:'
                + "".join(chr(i) for i in range(32))
                + "\u2581\U0001f600\u4e2d\u00e9\u00a0\u0301"
            )
            samples += ["".join(rng.choices(alphabet, k=rng.randrange(1, 4000))) for _ in range(100)]
            for i, sample in enumerate(samples):
                response = await client.post(
                    args.runner_url + "/tokenize", json={"content": sample, "add_special": False, "parse_special": True}
                )
                response.raise_for_status()
                reference = response.json()["tokens"]
                actual = counter.tokenizer.encode(sample, add_special_tokens=False).ids
                if reference != actual:
                    raise ValueError(f"Tokenizer mismatch on synthetic sample {i}")
            emit("parity", cases=len(samples), mismatches=0)

        base = {
            "model": supervisor.model,
            "stream": False,
            "think": False,
            "truncate": False,
            "shift": False,
            "logprobs": True,
            "top_logprobs": 20,
        }
        for target in args.tokenize_sizes:
            if not 512 <= target <= INPUT_TOKEN_LIMIT + 1:
                raise ValueError(f"Tokenization-only probes must be between 512 and {INPUT_TOKEN_LIMIT + 1} tokens.")
            prompt = capacity_messages(counter, target)
            response = await client.post(
                args.runner_url + "/tokenize",
                json={"content": render_gemma(prompt), "add_special": False, "parse_special": True},
            )
            response.raise_for_status()
            exact = counter.tokenizer.encode(render_gemma(prompt), add_special_tokens=False).ids
            if response.json()["tokens"] != exact:
                raise ValueError("Near-cap token ID mismatch")
            try:
                check_budget(prompt, counter)
                accepted = True
            except ContextFull:
                accepted = False
            if accepted != (target <= INPUT_TOKEN_LIMIT):
                raise ValueError("Unexpected context preflight result")
            emit("tokenize_only", input_tokens=target, token_ids_match=True, preflight_accepted=accepted)
        if args.probabilities:
            for index, (temp, top_k, top_p) in enumerate(
                [(0, 64, 0.95), (0.5, 1, 0.2), (1, 64, 0.95), (2, 262144, 1), (0, 64, 0.95), (0, 1, 0.2)]
            ):
                payload = {
                    **base,
                    "messages": messages,
                    "options": {
                        "num_ctx": CONTEXT_SIZE,
                        "num_predict": 1,
                        "temperature": temp,
                        "top_k": top_k,
                        "top_p": top_p,
                        "seed": 17,
                    },
                }
                data, timing = await bounded_post(
                    client, supervisor.url + "/api/chat", payload, args.deadline, args.minimum_ram_mib
                )
                first = (data.get("logprobs") or [{}])[0]
                labels = {
                    e["token"]: e["logprob"] for e in first.get("top_logprobs", []) if e["token"] in ("PASS", "BLOCK")
                }
                emit(
                    "probabilities",
                    run=index,
                    temperature=temp,
                    top_k=top_k,
                    top_p=top_p,
                    chosen=first.get("token"),
                    logprobs=labels,
                    input_tokens=data.get("prompt_eval_count"),
                    **timing,
                )

        if args.cache:
            extended = history + [{"kind": "user", "data": {"text": "Report status without changes."}}]
            cases = [
                ("cold", messages, False),
                ("repeat", messages, True),
                ("append", messages_for("runtime-diagnostic", policy, extended, batch, counter=counter), True),
                (
                    "policy_edit",
                    messages_for(
                        "runtime-diagnostic",
                        Policy(policy.rules, "Changed policy.", "new"),
                        extended,
                        batch,
                        counter=counter,
                    ),
                    True,
                ),
            ]
            for name, prompt, cached in cases:
                # Match Ollama's BOS handling. Private native endpoint is used
                # ONLY because the public API does not expose cache_n separately.
                payload = {
                    "prompt": render_gemma(prompt).removeprefix("<bos>"),
                    "cache_prompt": cached,
                    "n_predict": 1,
                    "temperature": 0,
                    "seed": 17,
                    "stream": False,
                    "n_probs": 20,
                    "post_sampling_probs": False,
                }
                data, timing = await bounded_post(
                    client, args.runner_url + "/completion", payload, args.deadline, args.minimum_ram_mib
                )
                emit(
                    "cache",
                    case=name,
                    expected_tokens=counter.count(prompt),
                    native=data.get("timings"),
                    truncated=data.get("truncated"),
                    **timing,
                )

        for target in args.context_sizes:
            if not 512 <= target <= INPUT_TOKEN_LIMIT:
                raise ValueError(f"Context probes must be between 512 and {INPUT_TOKEN_LIMIT} input tokens.")
            prompt = capacity_messages(counter, target)
            # Validate complete near-cap IDs even if generation later times out.
            response = await client.post(
                args.runner_url + "/tokenize",
                json={"content": render_gemma(prompt), "add_special": False, "parse_special": True},
            )
            response.raise_for_status()
            exact = counter.tokenizer.encode(render_gemma(prompt), add_special_tokens=False).ids
            if response.json()["tokens"] != exact:
                raise ValueError("Near-cap token ID mismatch")
            emit("capacity_start", input_tokens=target, token_ids_match=True, ram=memory())
            payload = {
                **base,
                "messages": prompt,
                "options": {"num_ctx": CONTEXT_SIZE, "num_predict": 1, "temperature": 0},
            }
            try:
                data, timing = await bounded_post(
                    client, supervisor.url + "/api/chat", payload, args.deadline, args.minimum_ram_mib
                )
                if data.get("prompt_eval_count") != target:
                    raise ValueError("Live input count differs from preflight")
                emit(
                    "capacity",
                    input_tokens=target,
                    reported_tokens=data.get("prompt_eval_count"),
                    prompt_s=data.get("prompt_eval_duration", 0) / 1e9,
                    ram_after=memory(),
                    **timing,
                )
            except (httpx.TimeoutException, asyncio.TimeoutError):
                emit("capacity_timeout", input_tokens=target, deadline_s=args.deadline, ram_after=memory())
                break  # Do not keep queuing larger inference after a failed ramp.


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runner-url", required=True)
    parser.add_argument("--parity", action="store_true")
    parser.add_argument("--probabilities", action="store_true")
    parser.add_argument("--cache", action="store_true")
    parser.add_argument("--context-sizes", type=int, nargs="*", default=[])
    parser.add_argument(
        "--tokenize-sizes", type=int, nargs="*", default=[], help="Check native IDs and the cap without generation"
    )
    parser.add_argument("--deadline", type=float, default=120)
    parser.add_argument(
        "--minimum-ram-mib", type=int, default=512, help="Windows available-RAM stop floor for diagnostic inference"
    )
    args = parser.parse_args()
    url = urlsplit(args.runner_url)
    if (
        url.scheme != "http"
        or url.hostname != "127.0.0.1"
        or not url.port
        or url.path
        or url.query
        or url.fragment
        or url.username
    ):
        parser.error("runner-url must be an explicit http://127.0.0.1:PORT without a path or credentials")
    if not 1 <= args.deadline <= 300:
        parser.error("deadline must be between 1 and 300 seconds")
    if args.minimum_ram_mib < 256:
        parser.error("minimum-ram-mib must be at least 256")
    try:
        asyncio.run(run(args))
    except ProbeResourceLimit as exc:
        emit("resource_stop", reason=str(exc))
        raise SystemExit(2) from None
