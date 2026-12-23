"""Suite-wide isolation: no test may touch a real local Ollama model, the user's settings or their records."""

import json

import httpx
import pytest

from coding_agent_firewall_proxy import model_memory
from coding_agent_firewall_proxy.harnesses.components import records


class FakeOllama:
    """Answers the two calls model_memory makes: /api/ps and the keep_alive=0 unload."""

    def __init__(self):
        self.loaded = []
        self.down = False
        self.requests = []

    def handle(self, request):
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, str(request.url), body))
        if self.down:
            raise httpx.ConnectError("Ollama is not running", request=request)
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": name, "model": name} for name in self.loaded]})
        if request.url.path == "/api/generate":
            self.loaded = [name for name in self.loaded if name != model_memory.full_name(body["model"])]
            return httpx.Response(200, json={"model": body["model"], "done": True, "done_reason": "unload"})
        return httpx.Response(404)

    @property
    def unloads(self):
        return [body for method, url, body in self.requests if url.endswith("/api/generate")]


@pytest.fixture(autouse=True)
def ollama(tmp_path, monkeypatch):
    fake = FakeOllama()
    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "isolated-config"))
    monkeypatch.setattr(records, "state_root", lambda: tmp_path / "isolated-records")
    monkeypatch.setattr(model_memory, "holders_directory", lambda: tmp_path / "model-holders")
    monkeypatch.setattr(
        model_memory, "ollama_client", lambda: httpx.Client(transport=httpx.MockTransport(fake.handle), timeout=5)
    )
    return fake
