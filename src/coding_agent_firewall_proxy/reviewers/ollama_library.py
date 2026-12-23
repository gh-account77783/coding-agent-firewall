"""What setup needs from Ollama: which installed models can review, and downloading a new one.

Listing reads names and metadata only; it never loads a model.
"""

from __future__ import annotations

import json
import re

import httpx

from ..contracts import FirewallError
from ..model_memory import full_name

REGISTRY = "https://registry.ollama.ai/v2"


def ollama_address(url):
    """A usable Ollama base URL; raises when it carries credentials or extra parts."""
    try:
        parsed = httpx.URL(url)
    except (httpx.InvalidURL, TypeError):
        raise FirewallError("That is not a valid address. Example: http://127.0.0.1:11434") from None
    if parsed.scheme not in ("http", "https") or not parsed.host or parsed.userinfo or parsed.query or parsed.fragment:
        raise FirewallError("Use an address such as http://127.0.0.1:11434, without a password or query.")
    return str(url).rstrip("/")


def installed_models(url):
    """Every model this Ollama lists, or None when it does not answer."""
    try:
        response = httpx.get(ollama_address(url) + "/api/tags", timeout=3, follow_redirects=False)
        rows = response.raise_for_status().json().get("models", [])
    except (httpx.HTTPError, ValueError, AttributeError):
        return None
    return [row for row in rows if isinstance(row, dict) and isinstance(row.get("name"), str)]


def is_cloud(row):
    return bool(row.get("remote_host")) or row["name"].rsplit(":", 1)[-1].endswith("cloud")


def can_review(row):
    """Cloud models are refused by the firewall; embedding models cannot answer at all."""
    capabilities = row.get("capabilities")
    return not is_cloud(row) and (not isinstance(capabilities, list) or "completion" in capabilities)


def same_model(first, second):
    """Ollama lists "name" as "name:latest"; both mean the same installed model."""
    return bool(first) and bool(second) and full_name(first) == full_name(second)


def thinks_first(url, name):
    """Whether this installed model thinks before every answer, which cannot be turned off."""
    from .ollama_profiles import always_thinks

    try:
        response = httpx.post(ollama_address(url) + "/api/show", json={"model": name}, timeout=5)
        return always_thinks(response.raise_for_status().json())
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


def gigabytes(size):
    return f"{size / 1e9:.1f} GB"


def valid_name(name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/:-]{0,199}", name):
        return "Type a model name such as gemma4:e4b."
    if full_name(name).rsplit(":", 1)[-1].endswith("cloud"):
        return "That is a cloud model. The firewall uses only models that run on your own computer here."
    return None


def download_size(name):
    """Bytes to download from ollama.com, or None when it cannot be told in advance."""
    path, tag = full_name(name).rsplit(":", 1)
    if "/" not in path:
        path = "library/" + path
    if path.count("/") != 1:
        return None  # Another registry, such as hf.co/...
    try:
        manifest = httpx.get(f"{REGISTRY}/{path}/manifests/{tag}", timeout=8).raise_for_status().json()
        return sum(layer["size"] for layer in manifest["layers"])
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None


def download(url, name, report):
    """Pull a model through Ollama's API, reporting (bytes done, bytes in total)."""
    parts = {}
    try:
        with httpx.stream("POST", ollama_address(url) + "/api/pull", json={"model": name}, timeout=None) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                event = json.loads(line) if line.strip() else {}
                if event.get("error"):
                    raise FirewallError("The download failed. Check the model name on ollama.com and your connection.")
                if event.get("digest") and event.get("total"):
                    parts[event["digest"]] = (event.get("completed", 0), event["total"])
                    report(sum(done for done, _ in parts.values()), sum(total for _, total in parts.values()))
                if event.get("status") == "success":
                    return
    except KeyboardInterrupt:
        raise FirewallError("Download stopped. Ollama keeps the finished part, so trying again continues it.") from None
    except (httpx.HTTPError, ValueError) as error:
        if isinstance(error, FirewallError):
            raise
        raise FirewallError("The download did not finish. Check that Ollama is running, then try again.") from None
    raise FirewallError("The download did not finish. Try again to continue it.")
