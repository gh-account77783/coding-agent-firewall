# Retired OpenCode V1 provider profile

Historical OpenCode 1.19.5 Chat Completions integration. Replaced by the pinned V2
native plugin, shared reviewer and native question-form integration. See
[current usage](../../documentation/opencode.md).

- `adapter.py`: former header binding and exact declared-name checks.
- `opencode.example.json`: former custom proxy provider configuration.
- `USAGE.md`: former instructions, preserved as a snapshot with original links.
- `test_provider_proxy.py`: former profile-specific tests, outside active discovery.

These files are not imported or packaged as active code. Do not use the old
profile for new sessions. The HTTP runtime rejects its identifying session header
instead of silently treating it as a supported native integration. Generic API
proxy protocols and Claude Code remain active. No model weights, derived datasets,
credentials or private acceptance journals are part of this archive.
