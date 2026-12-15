"""Listing and downloading Ollama models for setup, against a stand-in server."""

import json

import httpx
import pytest

from coding_agent_firewall_proxy.contracts import FirewallError
from coding_agent_firewall_proxy.reviewers import ollama_library as library


@pytest.fixture
def server(monkeypatch):
    """Serve the module's requests from a function instead of the network."""

    def use(handler):
        client = httpx.Client(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(library.httpx, "get", lambda url, **kw: client.get(url))
        monkeypatch.setattr(
            library.httpx, "stream", lambda method, url, json, timeout: client.stream(method, url, json=json)
        )

    return use


def test_names_with_and_without_latest_are_the_same_model():
    assert library.same_model("owner/model", "owner/model:latest")
    assert not library.same_model("gemma4:e2b", "gemma4:e4b") and not library.same_model("", "gemma4:e4b")


@pytest.mark.parametrize(
    "row,usable",
    [
        ({"name": "a:1b", "capabilities": ["completion", "tools"]}, True),
        ({"name": "a:1b"}, True),  # older servers do not list capabilities
        ({"name": "a:1b", "capabilities": ["embedding"]}, False),
        ({"name": "a:cloud", "capabilities": ["completion"]}, False),
        ({"name": "a:31b-cloud"}, False),
        ({"name": "a:1b", "remote_host": "https://ollama.com:443"}, False),
    ],
)
def test_only_local_models_that_answer_can_review(row, usable):
    assert library.can_review(row) is usable


def test_a_server_that_does_not_answer_is_told_apart_from_an_empty_one(server):
    server(lambda request: httpx.Response(200, json={"models": []}))
    assert library.installed_models("http://127.0.0.1:11434") == []

    def refuse(request):
        raise httpx.ConnectError("refused")

    server(refuse)
    assert library.installed_models("http://127.0.0.1:11434") is None


@pytest.mark.parametrize("url", ["ftp://x", "http://user:pass@host", "http://host?x=1", "nonsense", ""])
def test_unusable_addresses_are_refused(url):
    with pytest.raises(FirewallError):
        library.ollama_address(url)


def test_the_download_size_adds_up_the_layers(server):
    asked = []

    def registry(request):
        asked.append(str(request.url))
        return httpx.Response(200, json={"layers": [{"size": 5}, {"size": 7}]})

    server(registry)
    assert library.download_size("gemma4:e4b") == 12 and library.download_size("owner/model") == 12
    assert asked == [
        "https://registry.ollama.ai/v2/library/gemma4/manifests/e4b",
        "https://registry.ollama.ai/v2/owner/model/manifests/latest",
    ]
    server(lambda request: httpx.Response(404))
    assert library.download_size("no-such-model") is None
    assert library.download_size("hf.co/owner/model") is None


def stream(*events):
    return httpx.Response(200, content="\n".join(json.dumps(event) for event in events))


def test_a_download_reports_progress_over_all_parts(server):
    layers = [
        {"digest": "a", "total": 10, "completed": 5},
        {"digest": "b", "total": 20},
        {"digest": "a", "total": 10, "completed": 10},
    ]
    server(lambda request: stream(*layers, {"status": "success"}))
    seen = []
    library.download("http://127.0.0.1:11434", "m", lambda done, total: seen.append((done, total)))
    assert seen == [(5, 10), (5, 30), (10, 30)]


@pytest.mark.parametrize(
    "response",
    [stream({"error": "file does not exist: private detail"}), stream({"status": "pulling"}), httpx.Response(500)],
)
def test_a_download_that_fails_or_stops_early_is_an_error(server, response):
    server(lambda request: response)
    with pytest.raises(FirewallError) as error:
        library.download("http://127.0.0.1:11434", "m", lambda *a: None)
    assert "private detail" not in str(error.value)


def test_cloud_and_malformed_names_are_explained():
    assert library.valid_name("gemma4:e4b") is None and library.valid_name("hf.co/a/b:Q4_K_M") is None
    assert (
        "cloud" in library.valid_name("glm-5.2:cloud") and library.valid_name("bad name") and library.valid_name("-x")
    )
