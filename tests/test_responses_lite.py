"""Compact native Responses must retain finalized actions without trusting deltas."""

import copy
import pytest

from coding_agent_firewall_proxy import protocols
from coding_agent_firewall_proxy.contracts import FirewallError


def stream(document, *, lite=True):
    chunks = protocols.events(protocols.render("responses", copy.deepcopy(document), True))
    if lite:
        chunks[-1]["response"]["output"] = []
    return "".join(protocols.sse(e) for e in chunks).encode()


def test_lite_message_survives_completed_empty_output():
    document = protocols.replacement("responses", "fixture", text="AFTER_CANCEL_READY")
    actions, recovered = protocols.extract("responses", stream(document), True)
    assert actions == []
    assert recovered["output"][0]["content"][0]["text"] == "AFTER_CANCEL_READY"


def test_lite_tools_are_extracted_before_any_release():
    document = protocols.replacement("responses", "fixture")
    document["output"] = [
        {
            "type": "custom_tool_call",
            "id": "item1",
            "call_id": "c1",
            "name": "exec",
            "input": 'text(await tools.exec_command({cmd:"read"}))',
            "status": "completed",
        }
    ]
    calls, recovered = protocols.extract("responses", stream(document), True)
    assert len(calls) == 1 and calls[0].name == "exec"
    assert calls[0].arguments == document["output"][0]["input"]
    # Regenerated stream uses only inspected finalized data, not original deltas.
    again, _ = protocols.extract("responses", protocols.render("responses", recovered, True), True)
    assert again == calls


@pytest.mark.parametrize("corruption", ["conflict", "unfinished", "duplicate", "sparse", "identity", "unknown_tool"])
def test_ambiguous_lite_output_is_not_released(corruption):
    doc = protocols.replacement("responses", "fixture", text="visible")
    chunks = protocols.events(stream(doc))
    done = next(e for e in chunks if e["type"] == "response.output_item.done")
    added = next(e for e in chunks if e["type"] == "response.output_item.added")
    if corruption == "conflict":
        chunks[-1]["response"]["output"] = [{**done["item"], "content": [{"type": "output_text", "text": "different"}]}]
    elif corruption == "unfinished":
        chunks.remove(done)
    elif corruption == "duplicate":
        chunks.insert(-1, copy.deepcopy(done))
    elif corruption == "sparse":
        added["output_index"] = done["output_index"] = 1
    elif corruption == "identity":
        done["item"]["id"] = "changed"
    else:
        added["item"]["type"] = done["item"]["type"] = "web_search_call"
    raw = "".join(protocols.sse(e) for e in chunks).encode()
    with pytest.raises(FirewallError):
        protocols.extract("responses", raw, True)
