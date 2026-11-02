# Retired experiments

This directory preserves the earlier training/data/evaluation prototypes and
Ollama template. They are historical reference, not the current runtime or a
supported retraining recipe. Their optional ML dependencies are not installed
with the proxy. Existing methodological and data-provenance limitations remain.

- `scripts/`: previously tracked training, data migration/audit and evaluation
  scripts. Local unpublished research scripts remain ignored here.
- `Modelfile`: retired local GGUF template; model weights are not distributed.
- `codex_subscription_gateway/`: retired HTTP subscription interception, native
  launcher, Code Mode contract, tests and documentation; native hooks replaced
  this integration. See its README before treating archived files as executable.
- `data/`, `models/`, `reports/`: local artifacts, if present, remain Git-ignored.
- `local-artifacts/`: ignored obsolete build output, pre-src metadata and caches.

The archived scripts resolve their data/report paths within `legacy/`. Existing
shared download caches and `.env` stay at the repository root. Relocation does
not run training, regenerate data, import old weights into Ollama or approve
artifacts for publication. No weights, datasets or reports are bundled.

Current product code is in `src/coding_agent_firewall_proxy/`. The active opt-in
supervisor diagnostic is [tools/probe_supervisor_runtime.py](../tools/probe_supervisor_runtime.py);
see [RUNTIME.md](../RUNTIME.md) for its supported use.
