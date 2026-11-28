"""Small OS credential adapter with provider/destination-bound service names."""

import re

from .contracts import FirewallError, digest


def backend():
    try:
        import keyring  # noqa: F401 - fail early when keyring is not installed
        from keyring.backend import get_all_keyring

        allowed = {
            "keyring.backends.Windows",
            "keyring.backends.macOS",
            "keyring.backends.SecretService",
            "keyring.backends.kwallet",
        }
        candidates = [item for item in get_all_keyring() if type(item).__module__ in allowed and item.priority > 0]
        return max(candidates, key=lambda item: item.priority)
    except Exception:
        raise FirewallError("OS credential store unavailable. Select an environment-variable credential.") from None


def service(config):
    from .reviewers.hosted import endpoint

    provider = config.get("supervisor_provider")
    url = endpoint(provider, config.get("supervisor_url"), config.get("supervisor_region") or "us-east-1")
    return "coding-agent-firewall/reviewer/" + digest({"provider": provider, "url": url})


def account(reference):
    if not isinstance(reference, str) or not re.fullmatch(r"[a-f0-9]{32}", reference):
        raise FirewallError("Invalid OS credential reference.")
    return reference


def read(config):
    try:
        value = backend().get_password(service(config), account(config.get("supervisor_credential_ref")))
    except FirewallError:
        raise
    except Exception:
        raise FirewallError("OS credential could not be read. Run configure.") from None
    if not value or "\n" in value or "\r" in value:
        raise FirewallError("OS reviewer credential is missing or invalid. Run configure.")
    return value


def write(config, secret):
    if not secret.strip() or "\n" in secret or "\r" in secret:
        raise FirewallError("API key must be a nonempty single line.")
    try:
        backend().set_password(service(config), account(config["supervisor_credential_ref"]), secret)
    except FirewallError:
        raise
    except Exception:
        raise FirewallError("OS credential could not be saved. Select an environment-variable credential.") from None


def delete(config):
    try:
        backend().delete_password(service(config), account(config["supervisor_credential_ref"]))
    except Exception:
        # Used only to roll back a newly created entry; never remove an old key.
        pass
