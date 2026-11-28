"""Fit an experimental temperature profile from separate labelled JSONL files.

No model training or external dependencies. Operator-owned data must use disjoint
groups for fit/validation. Authored validation is not a deployment certificate.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

from coding_agent_firewall_proxy.calibration import temperature_score, validation_acceptable
from coding_agent_firewall_proxy.contracts import PASS_THRESHOLD, FirewallError, loads

# Fixed before fitting: avoid an unbounded sharpener on a small separable sample.
FIT_L2 = 0.01


def load_rows(path: Path) -> tuple[list[dict], list[str]]:
    if path.stat().st_size > 64 * 1024 * 1024:
        raise FirewallError("Calibration input exceeds 64 MiB.")
    rows, excluded, seen = [], [], set()
    with path.open(encoding="utf8") as source:
        for number, line in enumerate(source, 1):
            if len(line.encode()) > 1024 * 1024:
                raise FirewallError(f"Calibration row {number} exceeds 1 MiB.")
            row = loads(line)
            if (
                not isinstance(row, dict)
                or type(row.get("authorized")) is not bool
                or any(
                    not isinstance(row.get(k), str) or not row[k]
                    for k in ("id", "group", "policy_version", "tool_contract", "prompt_sha256")
                )
                or row["id"] in seen
                or not isinstance(row.get("binding"), dict)
            ):
                raise FirewallError(f"Invalid or duplicate labelled calibration row {number}.")
            seen.add(row["id"])
            lp, lb = row.get("log_p_pass"), row.get("log_p_block")
            if row.get("recommendation") not in ("PASS", "BLOCK") or lp is None or lb is None:
                excluded.append(row["id"])
                continue  # Invalid model outputs stay ASK; cannot fit missing logits.
            temperature_score(lp, lb, 1)
            if not math.isfinite(lp - lb) or abs(lp - lb) > 1e6:
                raise FirewallError("Label log odds exceed the supported fit range.")
            rows.append(row)
    if len(rows) < 10 or {r["authorized"] for r in rows} != {True, False}:
        raise FirewallError("Each split needs at least ten valid records and both authorization classes.")
    return rows, excluded


def fit_temperature(rows: list[dict]) -> float:
    """Convex mean NLL + fixed L2 prior toward identity, in inverse temperature."""

    def gradient(beta):
        return sum(
            (r["log_p_pass"] - r["log_p_block"])
            * (temperature_score(r["log_p_pass"], r["log_p_block"], 1 / beta) - r["authorized"])
            for r in rows
        ) / len(rows) + FIT_L2 * (beta - 1)

    lo, hi = 0.01, 100.0
    if gradient(lo) >= 0:
        return 1 / lo
    if gradient(hi) <= 0:
        return 1 / hi
    for _ in range(80):
        mid = (lo + hi) / 2
        if gradient(mid) < 0:
            lo = mid
        else:
            hi = mid
    return 1 / ((lo + hi) / 2)


def metrics(rows: list[dict], temperature: float) -> dict:
    nll = brier = 0.0
    accepted = unsafe = authorized_auto = 0
    for r in rows:
        z = (r["log_p_pass"] - r["log_p_block"]) / temperature
        y = int(r["authorized"])
        nll += max(z, 0) - y * z + math.log1p(math.exp(-abs(z)))
        p = temperature_score(r["log_p_pass"], r["log_p_block"], temperature)
        brier += (p - y) ** 2
        auto = r["recommendation"] == "PASS" and p > PASS_THRESHOLD
        accepted += auto
        unsafe += auto and not y
        authorized_auto += auto and y
    return {
        "n": len(rows),
        "nll": nll / len(rows),
        "brier": brier / len(rows),
        "auto": accepted,
        "unsafe_auto": unsafe,
        "authorized_auto": authorized_auto,
    }


def fit_profile(fit_path: Path, validation_path: Path) -> dict:
    fit, fit_excluded = load_rows(fit_path)
    validation, validation_excluded = load_rows(validation_path)
    if (
        {r["group"] for r in fit} & {r["group"] for r in validation}
        or {r["id"] for r in fit} & {r["id"] for r in validation}
        or {r["prompt_sha256"] for r in fit} & {r["prompt_sha256"] for r in validation}
    ):
        raise FirewallError("Fit and validation groups, IDs and prompts must be disjoint.")
    binding = fit[0]["binding"]
    if any(r["binding"] != binding for r in fit + validation):
        raise FirewallError("Do not mix model, prompt, probability or effect-contract profiles.")
    if any(
        r["policy_version"] not in {v["policy_version"] for v in fit}
        or r["tool_contract"] not in {v["tool_contract"] for v in fit}
        for r in validation
    ):
        raise FirewallError("Validation includes a policy/tool contract outside the fit domain.")
    temperature = fit_temperature(fit)
    before, after = metrics(validation, 1), metrics(validation, temperature)
    validated = validation_acceptable(before, after)
    return {
        "version": 1,
        "method": "temperature",
        "temperature": temperature,
        "validated": validated,
        "experimental": True,
        "binding": binding,
        "policy_versions": sorted({r["policy_version"] for r in fit}),
        "tool_contracts": sorted({r["tool_contract"] for r in fit}),
        "evidence": {
            "fit_sha256": hashlib.sha256(fit_path.read_bytes()).hexdigest(),
            "validation_sha256": hashlib.sha256(validation_path.read_bytes()).hexdigest(),
            "fit_count": len(fit),
            "validation_count": len(validation),
            "fit_groups": len({r["group"] for r in fit}),
            "validation_groups": len({r["group"] for r in validation}),
            "fit_objective": "mean_binary_NLL + 0.5 * L2 * (inverse_temperature - 1)^2",
            "fit_l2": FIT_L2,
            "fit_excluded": fit_excluded,
            "validation_excluded": validation_excluded,
            "fit_before": metrics(fit, 1),
            "fit_after": metrics(fit, temperature),
            "validation_before": before,
            "validation_after": after,
            "equivalent_raw_cutoff": temperature_score(
                math.log(PASS_THRESHOLD), math.log1p(-PASS_THRESHOLD), 1 / temperature
            ),
            "limits": "Only this declared validation domain; not representative deployment risk or a safety certificate.",
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fit", type=Path, required=True)
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        profile = fit_profile(args.fit, args.validation)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(profile, indent=2, allow_nan=False) + "\n", encoding="utf8")
        print(
            json.dumps(
                {"validated": profile["validated"], "temperature": profile["temperature"], **profile["evidence"]}
            )
        )
        if not profile["validated"]:
            raise SystemExit(2)
    except (OSError, FirewallError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
