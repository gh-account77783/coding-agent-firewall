"""Free the local Ollama reviewer model once no firewall launcher needs it.

Each launcher holds an OS lock on its own holder file while the coding agent runs; the OS
drops the lock if the launcher crashes. When a launcher exits, or configure switches to a
different model, the model is unloaded only if no other live launcher holds it. Only a
loopback Ollama is touched: a remote or shared server and hosted reviewers are left alone.
"""

from __future__ import annotations

import contextlib
import ctypes
import ipaddress
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

import httpx

from .contracts import digest
from .programs import find, windows_tool

DEFAULT_URL = "http://127.0.0.1:11434"
UNLOAD_TIMEOUT_SECONDS = 5


def holders_directory():
    from .settings import config_directory

    return config_directory() / "model-holders"


def ollama_client():
    from .reviewers.http import DIRECT

    return httpx.Client(timeout=UNLOAD_TIMEOUT_SECONDS, mounts=DIRECT)


def full_name(model):
    """Ollama lists an untagged model under its :latest tag."""
    return model if ":" in model.rsplit("/", 1)[-1] else model + ":latest"


def local_model(config):
    """(url, model) for a selected local Ollama reviewer model, else None."""
    if (config.get("supervisor_provider") or "ollama") != "ollama" or not config.get("supervisor_model"):
        return None
    url = (config.get("supervisor_url") or DEFAULT_URL).rstrip("/")
    try:
        host = httpx.URL(url).host
        loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return None
    return (url, full_name(config["supervisor_model"])) if loopback else None


def holder_prefix(config):
    url, model = local_model(config)
    return digest(f"{httpx.URL(url).port or 80}\n{model}")[:24]


@contextlib.contextmanager
def _changing(config):
    """One launcher at a time starts to use this model or unloads it, so none loses a model it has just begun to use.

    Never blocks a launch for long: after a slow or dead Ollama has had its time, go on without the lock."""
    from .harnesses.components.locking import lock_file

    directory = holders_directory()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / (holder_prefix(config) + ".change")
    deadline = time.monotonic() + 2 * UNLOAD_TIMEOUT_SECONDS + 1
    while (handle := lock_file(path)) is None and time.monotonic() < deadline:
        time.sleep(0.05)
    try:
        yield
    finally:
        if handle is not None:
            handle.close()


@contextlib.contextmanager
def holding(config):
    """Mark the model as in use for the duration of a launch, then release it."""
    if local_model(config) is None:
        yield
        return
    from .harnesses.components.locking import lock_file

    directory = holders_directory()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / f"{holder_prefix(config)}-{uuid.uuid4().hex}.lock"
    with _changing(config):
        handle = lock_file(path)
    try:
        yield
    finally:
        if handle is not None:
            handle.close()
        with contextlib.suppress(OSError):
            path.unlink()
        report(release(config), config)


def in_use(config):
    """Whether a live launcher holds this model; removes holders left by crashed launchers."""
    from .harnesses.components.locking import lock_file

    directory = holders_directory()
    if not directory.is_dir():
        return False
    held = False
    for path in directory.glob(holder_prefix(config) + "-*.lock"):
        handle = lock_file(path)
        if handle is None:
            held = True
            continue
        handle.close()
        with contextlib.suppress(OSError):
            path.unlink()
    return held


def release(config):
    """Unload the model unless another launcher holds it.
    Returns skipped, in_use, not_loaded, unloaded or unavailable."""
    target = local_model(config)
    if target is None:
        return "skipped"
    with _changing(config):
        return "in_use" if in_use(config) else _unload(config, *target)


def _unload(config, url, model):
    try:
        with ollama_client() as client:
            loaded = client.get(url + "/api/ps").raise_for_status().json().get("models", [])
            if not any(model in (full_name(item.get("name", "")), full_name(item.get("model", ""))) for item in loaded):
                return "not_loaded"
            client.post(
                url + "/api/generate", json={"model": config["supervisor_model"], "keep_alive": 0}
            ).raise_for_status()
    except (httpx.HTTPError, ValueError, AttributeError):
        return "unavailable"
    return "unloaded"


def free_ram():
    """Bytes of memory programs can still get, or None when this system does not say."""
    try:
        if sys.platform == "win32":

            class Status(ctypes.Structure):
                _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (name, ctypes.c_ulonglong) for name in ("total", "free", "p1", "p2", "v1", "v2", "v3")
                ]

            status = Status(size=ctypes.sizeof(Status))
            return status.free if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
        if sys.platform == "darwin":
            text = subprocess.run(["/usr/bin/vm_stat"], capture_output=True, text=True, timeout=5).stdout
            page = int(re.search(r"page size of (\d+)", text)[1])
            return page * sum(
                int(n) for n in re.findall(r"Pages (?:free|inactive|purgeable|speculative):\s+(\d+)", text)
            )
        found = re.search(r"MemAvailable:\s+(\d+) kB", Path("/proc/meminfo").read_text(encoding="utf-8"))
        return int(found[1]) * 1024 if found else None
    except (OSError, subprocess.SubprocessError, TypeError, ValueError):
        return None


def free_graphics_memory():
    """Bytes free on NVIDIA cards; 0 without one. Other cards do not tell, so they are not counted."""
    installed = windows_tool("nvidia-smi.exe") if os.name == "nt" else None
    program = installed if installed and os.path.isfile(installed) else find("nvidia-smi")
    try:
        if not program:
            return 0
        command = [program, "--query-gpu=memory.free", "--format=csv,noheader,nounits"]
        hidden = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        text = subprocess.run(command, capture_output=True, text=True, timeout=5, **hidden).stdout
        return sum(int(line) for line in text.split()) * 1024 * 1024
    except (OSError, subprocess.SubprocessError, ValueError):
        return 0


def too_large(config):
    """Why this local model will probably not fit now, or None. A model needs at least its own size in memory.

    Nothing is loaded for this. A model that is already loaded fits."""
    target = local_model(config)
    if target is None:
        return None
    url, model = target
    try:
        with ollama_client() as client:
            loaded, installed = (
                next(
                    (
                        row
                        for row in client.get(url + path).raise_for_status().json().get("models", [])
                        if full_name(row["name"]) == model
                    ),
                    None,
                )
                for path in ("/api/ps", "/api/tags")
            )
        size = 0 if loaded else (installed or {}).get("size") or 0
    except (httpx.HTTPError, ValueError, AttributeError, KeyError, TypeError):
        return None
    ram = free_ram() if size else None
    if ram is None or size <= ram:
        return None
    graphics = free_graphics_memory()
    if size <= ram + graphics:
        return None
    where = "RAM and NVIDIA graphics memory together" if graphics else "RAM"
    return (
        f"{config['supervisor_model']} needs at least {size / 1e9:.1f} GB of memory, and only "
        f"{(ram + graphics) / 1e9:.1f} GB is free now ({where}). It may not load, or be very slow. "
        "Close other programs or choose a smaller model."
    )


def report(outcome, config, label="Reviewer model"):
    model = config.get("supervisor_model")
    if outcome == "unloaded":
        print(f"{label} {model} unloaded from memory.", file=sys.stderr)
    elif outcome == "in_use":
        print(f"{label} {model} stays loaded: another firewall session is using it.", file=sys.stderr)
