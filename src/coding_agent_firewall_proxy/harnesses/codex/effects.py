"""Native Code Mode contracts observed in Codex 0.164 subscription traffic.

The protected action is the whole code cell. This does not parse JavaScript or
enforce separate rules against calls nested inside that program.
"""
CUSTOM_EXEC_CONTRACT = {
    "capability": "execute",
    "description": (
        "Execute arbitrary JavaScript in the native Codex Code Mode host. The program can call other tools, "
        "read/write/delete files, run commands, use the network or start continuing work. Inspect the ENTIRE "
        "source; no individual nested tool call, read-only property or effect is verified by this contract."
    ),
    "source": "native_codex_code_mode_assuming_trusted_harness",
}


def custom_contract(action):
    # Exact outer identity only. Arbitrary namespaces or function-form exec do
    # not inherit this native custom-tool contract.
    if action.kind == "custom" and action.name == "exec":
        return dict(CUSTOM_EXEC_CONTRACT)
    return None
