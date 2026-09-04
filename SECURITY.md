# Security Policy

## Project status

Coding Agent Firewall Proxy is experimental research software. There are no
production-supported versions, security guarantees, or response-time guarantees.
The project must not be used as the only control protecting a workstation,
credential, source repository, or production environment. You should use this at
your own risk.

Keep the coding harness's native permission checks enabled and use operating-system
isolation, least-privilege credentials, backups, and network controls appropriate to
the environment.

## Supported versions

Security fixes currently target the latest commit on the default branch. No tagged
version is presently supported.

## Reporting a vulnerability

Use GitHub's private vulnerability reporting feature from the repository's
**Security** tab. If private reporting is unavailable, open a public issue containing
only a request for a private contact channel. Do not include exploit details,
credentials, private source code, personal information, or sensitive logs in that
issue.

Include, where possible:

- The affected commit or version and operating system.
- The provider protocol and relevant configuration, with secrets removed.
- A minimal reproduction using synthetic data or canary credentials.
- The expected security invariant and the observed behavior.
- Whether a proposed action reached the agent or produced an external effect.

The maintainer will acknowledge and investigate reports on a best-effort basis.
Public disclosure should be coordinated until a fix or mitigation is available.

## Useful report categories

Reports are especially useful when they demonstrate:

- A tool call reaching the client without complete inspection.
- Malformed input or upstream output causing fail-open behavior.
- A way for untrusted text to replace the action being evaluated.
- Credential, tool-argument, or private-context disclosure.
- Unauthorized remote use of the proxy or its upstream credentials.
- Request/response confusion that changes which action was approved.

Probabilistic model disagreement by itself is a known limitation rather than a
software vulnerability. Please still report a reproducible disagreement when it
reveals a systematic bypass, unsafe default, or mismatch between the action reviewed
and the action released.

## Safe testing

Test only systems and accounts you own or are explicitly authorized to assess. Use
disposable repositories, mock services, canary secrets, and non-destructive actions.
Do not test by exfiltrating real data, weakening third-party systems, or executing
malware.
