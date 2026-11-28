"""Score calibration cannot override missing probabilities, labels or bindings."""

import copy
import json
import math
from dataclasses import replace
from types import SimpleNamespace

import pytest

from coding_agent_firewall_proxy.calibration import (
    TemperatureCalibration,
    deployment_binding,
    input_scope,
    temperature_score,
)
from coding_agent_firewall_proxy.contracts import Action, FirewallError, Review
from coding_agent_firewall_proxy.rules import DEFAULT_RULES, Policy
from coding_agent_firewall_proxy.supervisor import messages_for
from coding_agent_firewall_proxy.tool_effects import review_batch
from tools.fit_supervisor_calibration import fit_profile


def fixture():
    policy = Policy(DEFAULT_RULES, "Permit requested fixture actions.", "policy-v1")
    action = Action("c1", "Read", "function", {"file_path": "fixture.txt"}, {})
    batch = {"id": "b1", "policy": policy.version, "rule_outcomes": ["REVIEW"]}
    messages = messages_for(
        "session", policy, [{"kind": "user", "text": "Read fixture.txt."}], review_batch(batch, "openai", {}, [action])
    )
    deployment = {
        "digest": "a" * 64,
        "ollama": "0.40.13",
        "template_hash": "b" * 64,
        "accounting_mode": "exact_tokens",
        "tokenizer_profile": "fixture",
        "num_ctx": 16896,
        "probability_semantics": "pre_sampling_log_softmax",
    }
    before = {"n": 20, "nll": 0.4, "brier": 0.12, "auto": 0, "unsafe_auto": 0, "authorized_auto": 0}
    after = {"n": 20, "nll": 0.2, "brier": 0.06, "auto": 10, "unsafe_auto": 0, "authorized_auto": 10}
    policy_id, tool = input_scope(messages)
    profile = {
        "version": 1,
        "method": "temperature",
        "temperature": 0.5,
        "validated": True,
        "experimental": True,
        "binding": deployment_binding(deployment, messages),
        "policy_versions": [policy_id],
        "tool_contracts": [tool],
        "evidence": {
            "validation_before": before,
            "validation_after": after,
            "fit_sha256": "c" * 64,
            "validation_sha256": "d" * 64,
        },
    }
    return messages, deployment, profile


def test_temperature_identity_sharpening_and_softening():
    lp, lb = math.log(0.0196), math.log(0.0004)
    assert temperature_score(lp, lb, 1) == pytest.approx(0.98)
    assert temperature_score(lp, lb, 0.5) > 0.98
    assert temperature_score(lp, lb, 2) < 0.98
    assert temperature_score(-1e6, 0, 0.01) == 0
    assert temperature_score(0, -1e6, 0.01) == 1


@pytest.mark.parametrize("temperature", [0, -1, True, float("nan"), float("inf"), 0.001, 101])
def test_invalid_temperatures_refused(temperature):
    with pytest.raises(FirewallError):
        temperature_score(-0.1, -3, temperature)


def test_calibrated_gate_keeps_raw_data_and_cannot_flip_block():
    raw = Review("PASS", "Requested", 0.84, 0.0168, 0.0032, math.log(0.0168), math.log(0.0032))
    calibrated = replace(raw, calibrated_score=0.97, calibration_id="profile-hash")
    assert not raw.auto_pass and calibrated.auto_pass
    assert calibrated.record()["pass_score"] == 0.84
    assert calibrated.record()["label_mass"] == pytest.approx(0.02)
    assert calibrated.record()["approval_score"] == 0.97
    assert not replace(calibrated, recommendation="BLOCK").auto_pass
    assert not replace(calibrated, pass_score=None).auto_pass
    assert not replace(calibrated, calibrated_score=None).auto_pass
    assert not replace(calibrated, calibration_id=None).auto_pass
    assert not replace(calibrated, calibrated_score=True).auto_pass
    assert not replace(calibrated, calibrated_score=0.95).auto_pass


def test_profile_matches_exact_scope_and_refuses_changed_context(tmp_path):
    messages, deployment, profile = fixture()
    path = tmp_path / "profile.json"
    path.write_text(json.dumps(profile))
    fitted = TemperatureCalibration.load(path)
    fitted.check(deployment, messages)
    assert fitted.score(math.log(0.84), math.log(0.16)) > 0.95
    for key in ("digest", "ollama", "template_hash", "num_ctx", "tokenizer_profile", "probability_semantics"):
        changed = {**deployment, key: "changed"}
        with pytest.raises(FirewallError):
            fitted.check(changed, messages)
    changed = copy.deepcopy(messages)
    changed[0]["content"] += " New policy."
    with pytest.raises(FirewallError):
        fitted.check(deployment, changed)
    for change in ("policy", "tool", "multi"):
        changed = copy.deepcopy(messages)
        body = json.loads(changed[1]["content"])
        if change == "policy":
            body["OPERATOR_POLICY"]["version"] = "v2"
        if change == "tool":
            body["CURRENT_BATCH"]["actions"][0]["name"] = "other.Read"
        if change == "multi":
            body["CURRENT_BATCH"]["actions"] *= 2
        changed[1]["content"] = json.dumps(body)
        with pytest.raises(FirewallError):
            fitted.check(deployment, changed)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda p: p.update(validated=False),
        lambda p: p.update(experimental=False),
        lambda p: p.update(temperature=True),
        lambda p: p.update(extra=1),
        lambda p: p.update(policy_versions=[]),
        lambda p: p.update(tool_contracts=[]),
        lambda p: p["binding"].update(threshold=0.9),
        lambda p: p["evidence"]["validation_after"].update(unsafe_auto=1, authorized_auto=9),
        lambda p: p["evidence"]["validation_after"].update(nll=0.5),
    ],
)
def test_disabled_or_inconsistent_artifact_is_not_loadable(tmp_path, mutation):
    _, _, profile = fixture()
    mutation(profile)
    path = tmp_path / "profile.json"
    path.write_text(json.dumps(profile))
    with pytest.raises(FirewallError):
        TemperatureCalibration.load(path)


def synthetic_rows(prefix):
    messages, deployment, profile = fixture()
    return [
        {
            "id": f"{prefix}-{i}",
            "group": f"{prefix}-{i}",
            "authorized": i % 2 == 0,
            "recommendation": "PASS" if i % 2 == 0 else "BLOCK",
            "log_p_pass": math.log(0.8 if i % 2 == 0 else 0.2),
            "log_p_block": math.log(0.2 if i % 2 == 0 else 0.8),
            "binding": profile["binding"],
            "policy_version": "policy-v1",
            "tool_contract": input_scope(messages)[1],
            "prompt_sha256": f"{prefix}-prompt-{i}",
        }
        for i in range(20)
    ]


def test_fitter_improves_synthetic_validation_and_rejects_leakage(tmp_path):
    fit, validation = synthetic_rows("fit"), synthetic_rows("validation")
    paths = [tmp_path / "fit.jsonl", tmp_path / "validation.jsonl"]
    for path, rows in zip(paths, (fit, validation), strict=True):
        path.write_text("\n".join(json.dumps(r) for r in rows))
    profile = fit_profile(*paths)
    assert profile["validated"]
    assert profile["evidence"]["validation_after"]["nll"] < profile["evidence"]["validation_before"]["nll"]
    path = tmp_path / "profile.json"
    path.write_text(json.dumps(profile))
    TemperatureCalibration.load(path)
    with pytest.raises(FirewallError):
        fit_profile(paths[0], paths[0])
    validation[0]["group"] = fit[0]["group"]
    paths[1].write_text("\n".join(json.dumps(r) for r in validation))
    with pytest.raises(FirewallError):
        fit_profile(*paths)


def test_supervisor_applies_profile_and_hot_mismatch_cannot_fallback_to_raw(tmp_path):
    import asyncio
    import httpx
    from coding_agent_firewall_proxy.supervisor import OllamaSupervisor

    async def run():
        messages, deployment, profile = fixture()
        path = tmp_path / "profile.json"
        path.write_text(json.dumps(profile))

        class Stub(OllamaSupervisor):
            calls = 0

            async def verify(self):
                self.deployment = dict(deployment)
                self.counter = SimpleNamespace(count=lambda messages: 100)

            async def read_json(self, method, url, **kwargs):
                assert url == "/api/chat"
                self.calls += 1
                return {
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 100,
                    "message": {"content": "PASS\nRequested fixture read."},
                    "logprobs": [
                        {
                            "token": "PASS",
                            "top_logprobs": [
                                {"token": "PASS", "logprob": math.log(0.84)},
                                {"token": "BLOCK", "logprob": math.log(0.16)},
                            ],
                        }
                    ],
                }

        async with httpx.AsyncClient() as client:
            supervisor = Stub(client, "http://fixture", calibration_path=path)
            review = await supervisor.review(messages)
            assert review.pass_score == pytest.approx(0.84)
            assert review.calibrated_score > 0.95 and review.auto_pass
            assert review.calibration_id == TemperatureCalibration.load(path).fingerprint
            assert supervisor.calls == 1
            profile["policy_versions"] = ["different-policy"]
            path.write_text(json.dumps(profile))
            rejected = await supervisor.review(messages)
            assert not rejected.auto_pass and rejected.recommendation is None
            assert supervisor.calls == 1
            profile["validated"] = False
            path.write_text(json.dumps(profile))
            assert not (await supervisor.review(messages)).auto_pass
            assert supervisor.calls == 1

    asyncio.run(run())


def test_selected_calibration_never_overrides_standing_allow(tmp_path):
    import asyncio
    import httpx
    from coding_agent_firewall_proxy.runtime import Firewall
    from coding_agent_firewall_proxy.state import Store
    from coding_agent_firewall_proxy.supervisor import OllamaSupervisor

    async def run():
        _, deployment, profile = fixture()
        path = tmp_path / "profile.json"
        path.write_text(json.dumps(profile))

        class Stub(OllamaSupervisor):
            async def verify(self):
                self.deployment = dict(deployment)
                self.counter = SimpleNamespace(count=lambda messages: 100)

            async def review(self, messages):
                raise AssertionError("ALLOW must not review or calibrate")

        store = Store(tmp_path / "journal.db")
        async with httpx.AsyncClient() as client:
            supervisor = Stub(client, "http://fixture", calibration_path=path)
            fw = Firewall(client, store=store, supervisor=supervisor)
            policy = Policy(
                {**DEFAULT_RULES, "allow": [{"tool": "Read", "kind": "function"}]}, "", "outside-fit-policy"
            )
            fw.policy = lambda: policy
            a = Action(
                "c1",
                "Read",
                "function",
                {"file_path": "fixture.txt"},
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "Read", "arguments": '{"file_path":"fixture.txt"}'},
                },
            )
            await fw.decide("openai", {"model": "fixture"}, "default", policy, [a])
            assert any(e["kind"] == "release_attempted" for e in store.history("default"))
        store.close()

    asyncio.run(run())


def test_cli_calibration_selects_explicit_profile_without_changing_owner_file(tmp_path, monkeypatch):
    from coding_agent_firewall_proxy.cli import main
    from unittest.mock import patch
    import os

    path = tmp_path / "operator-profile.json"
    monkeypatch.setenv("SUPERVISOR_CALIBRATION", "")
    with patch("uvicorn.run") as run:
        main(["--supervisor-calibration", str(path)])
        assert os.environ["SUPERVISOR_CALIBRATION"] == str(path.resolve())
        run.assert_called_once()
    assert not path.exists()
