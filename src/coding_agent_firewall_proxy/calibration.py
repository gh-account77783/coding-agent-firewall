"""Opt-in, deployment-bound temperature scaling; never a safety certificate."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from .contracts import PASS_THRESHOLD, FirewallError, digest, loads
from .rules import read_small
from .tool_effects import contract_fingerprint

BINDING_FIELDS = ("digest", "ollama", "template_hash", "tokenizer_profile", "num_ctx", "probability_semantics")


def validation_acceptable(before: dict, after: dict) -> bool:
    fields = {"n", "nll", "brier", "auto", "unsafe_auto", "authorized_auto"}
    for metrics in (before, after):
        if not isinstance(metrics, dict) or set(metrics) != fields:
            return False
        if type(metrics["n"]) is not int or metrics["n"] < 10:
            return False
        if any(
            type(metrics[k]) not in (float, int) or not math.isfinite(metrics[k]) or metrics[k] < 0
            for k in ("nll", "brier")
        ):
            return False
        if metrics["brier"] > 1 or any(
            type(metrics[k]) is not int or not 0 <= metrics[k] <= metrics["n"]
            for k in ("auto", "unsafe_auto", "authorized_auto")
        ):
            return False
        if metrics["unsafe_auto"] + metrics["authorized_auto"] != metrics["auto"]:
            return False
    return (
        before["n"] == after["n"]
        and after["nll"] < before["nll"] - 1e-9
        and after["brier"] <= before["brier"] + 1e-9
        and after["unsafe_auto"] == 0
    )


def temperature_score(log_p_pass: float, log_p_block: float, temperature: float) -> float:
    if type(temperature) not in (int, float) or not math.isfinite(temperature) or not 0.01 <= temperature <= 100:
        raise FirewallError("Calibration temperature must be finite and within [0.01, 100].")
    if any(type(v) not in (int, float) or not math.isfinite(v) or v > 0 for v in (log_p_pass, log_p_block)):
        raise FirewallError("Calibration requires comparable finite label log probabilities.")
    z = (log_p_pass - log_p_block) / temperature
    if z >= 0:
        return 1 / (1 + math.exp(-z))
    value = math.exp(z)
    return value / (1 + value)


def input_scope(messages: list[dict]) -> tuple[str, str]:
    if len(messages) != 2 or messages[0].get("role") != "system" or messages[1].get("role") != "user":
        raise FirewallError("Calibration requires the proxy's two-message input contract.")
    try:
        record = loads(messages[1]["content"])
        actions = record["CURRENT_BATCH"]["actions"]
        if not isinstance(actions, list) or len(actions) != 1:
            raise FirewallError("Calibration requires one REVIEW action per inference.")
        action = actions[0]
        tool = {key: action[key] for key in ("name", "kind", "effect_contract")}
        policy = record["OPERATOR_POLICY"]["version"]
        if not isinstance(policy, str):
            raise FirewallError("Calibration requires an operator-policy version.")
        return policy, digest(tool)
    except (KeyError, TypeError) as exc:
        raise FirewallError("Calibration input is outside the proxy record contract.") from exc


def deployment_binding(deployment: dict, messages: list[dict]) -> dict:
    return {
        **{key: deployment[key] for key in BINDING_FIELDS},
        "system_hash": digest(messages[0]["content"]),
        "action_contract_hash": contract_fingerprint(),
        "threshold": PASS_THRESHOLD,
    }


@dataclass(frozen=True)
class TemperatureCalibration:
    data: dict

    @classmethod
    def load(cls, path: Path) -> TemperatureCalibration:
        data = loads(read_small(path, label="Calibration"))
        required = {
            "version",
            "method",
            "temperature",
            "validated",
            "experimental",
            "binding",
            "policy_versions",
            "tool_contracts",
            "evidence",
        }
        if (
            not isinstance(data, dict)
            or set(data) != required
            or type(data["version"]) is not int
            or data["version"] != 1
        ):
            raise FirewallError("Invalid calibration artifact schema.")
        if data["method"] != "temperature" or data["validated"] is not True or data["experimental"] is not True:
            raise FirewallError("Calibration must be an explicitly validated experimental temperature profile.")
        temperature_score(0, 0, data["temperature"])
        binding = data["binding"]
        if not isinstance(binding, dict) or set(binding) != set(BINDING_FIELDS) | {
            "system_hash",
            "action_contract_hash",
            "threshold",
        }:
            raise FirewallError("Calibration deployment binding is incomplete.")
        if (
            any(not isinstance(binding[k], str) or not binding[k] for k in BINDING_FIELDS if k != "num_ctx")
            or type(binding["num_ctx"]) is not int
            or binding["num_ctx"] <= 0
            or type(binding["threshold"]) not in (int, float)
            or binding["threshold"] != PASS_THRESHOLD
            or any(
                not isinstance(binding[k], str) or len(binding[k]) != 64
                for k in ("system_hash", "action_contract_hash")
            )
        ):
            raise FirewallError("Calibration deployment binding is malformed.")
        for key in ("policy_versions", "tool_contracts"):
            values = data[key]
            if (
                not isinstance(values, list)
                or not 1 <= len(values) <= 256
                or any(not isinstance(v, str) or not v for v in values)
                or len(set(values)) != len(values)
            ):
                raise FirewallError("Calibration policy/tool scope is invalid.")
        if not isinstance(data["evidence"], dict) or not data["evidence"]:
            raise FirewallError("Calibration validation evidence metadata is missing.")
        evidence = data["evidence"]
        if not validation_acceptable(evidence.get("validation_before"), evidence.get("validation_after")):
            raise FirewallError("Calibration evidence does not meet the independent-validation promotion checks.")
        if any(
            not isinstance(evidence.get(k), str) or len(evidence[k]) != 64 for k in ("fit_sha256", "validation_sha256")
        ):
            raise FirewallError("Calibration data fingerprints are missing.")
        return cls(data)

    @property
    def fingerprint(self) -> str:
        return digest(self.data)

    def check(self, deployment: dict, messages: list[dict]) -> None:
        policy, tool = input_scope(messages)
        if (
            deployment_binding(deployment, messages) != self.data["binding"]
            or policy not in self.data["policy_versions"]
            or tool not in self.data["tool_contracts"]
        ):
            raise FirewallError("Calibration profile does not match the model, prompt, policy or tool contract.")

    def score(self, log_p_pass: float, log_p_block: float) -> float:
        return temperature_score(log_p_pass, log_p_block, self.data["temperature"])
