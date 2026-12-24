"""Patterns that recognize two kinds of shell command: one that names a secret file, and one that sends work to others.

They are regular expressions over the text of a command, never an interpreter: a script, an alias or a variable that
hides the name is not recognized. ``part`` is what a question shows, ``command`` where it goes on to the end.
"""

from __future__ import annotations

import re

SECRET_NAMES = [
    ".env",
    ".env.local",
    ".env.*.local",
    ".env.prod*",
    ".env.dev*",
    ".env.stag*",
    ".env.test*",
    ".env.bak*",
    ".env.backup*",
    ".envrc",
    "secrets.json",
    "secrets.y*ml",
    "secrets.toml",
    "service-account*.json",
    "service_account*.json",
    "client_secret*.json",
    "application_default_credentials.json",
    "*.tfstate",
    "*.tfstate.backup",
    "*.tfvars",
    "kubeconfig",
    ".dockerconfigjson",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.keystore",
    "*.jks",
    "*.ppk",
    "*.kdbx",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    ".netrc",
    ".pgpass",
    ".my.cnf",
    ".vault-token",
    ".npmrc",
    ".pypirc",
    ".git-credentials",
    ".htpasswd",
    "credentials",
    "credentials.json",
]

# PowerShell also takes curly quotes as quotes.
CURLY = "\u2018\u2019\u201a\u201b\u201c\u201d\u201e"

# A name counts where a word or a path part starts and ends, so .env.example and process.env do not. Two names are also
# ordinary words in code and text (item.key, "credentials"); they count only as a path or after a program that opens
# files. The public half of a key is no secret.
_WORDS = ("*.key", "credentials")
_START = r"(?<!--exclude=)(?:(?<=[\s/\\\"'=:(<@,])|\A)(?!public[\w-]*\.pem\b|cacert\.pem\b|id_\w+\.pub\b)"
_END = r"(?=[\s\"'`;|&<>),*?:]|\Z)"


def _spelled(names):
    return "|".join(re.escape(name).replace(r"\*", r"[^\s/\\\"'`;|&<>(),=]*") for name in names)


_OPENS = r"\b(?:cat|type|less|more|head|tail|get-content|gc|cp|copy|copy-item|mv|scp|curl|base64|openssl|xxd|strings|source)\s"

# Whole commands that name such a file and cannot show what is in it: is it there, is it ignored, put its name into
# .gitignore, write about it in a commit message. Every word is plain and every quoted text has nothing that a shell
# would run, so nothing else can be part of them.
_QUOTED = rf"(?:\"(?:[^\"$`\\{CURLY}]|\\n|`n)*\"|'[^'&|<>\n{CURLY}]*')"
_WORD = rf"(?:{_QUOTED}|[\w./\\:~*=-]+|\])"
_IGNORE = r"[\"']?(?:\.[\\/])?\.gitignore[\"']?"
_MESSAGE = rf"(?:{_QUOTED}|\"\$\(cat <<'EOF'\n[^$`\\\"]*\nEOF\n\s*\)\")"
_HARMLESS_STEP = (
    rf"(?:git (?:check-ignore|ls-files|status)(?: +{_WORD})*"
    rf"|(?:ls|dir|gci|get-childitem|test-path|stat|test|\[)(?: +{_WORD})*"
    rf"|(?:echo|printf)(?: +{_WORD})*(?: *>> *{_IGNORE})?"
    rf"|(?:cat|type|gc|get-content|(?:grep|rg)(?: -[qxFnivE]+)* {_WORD}) +{_IGNORE}"
    rf"|add-content (?:-path )?{_IGNORE}(?: +(?:-value +)?{_QUOTED})"
    r"|git add(?: (?:-A|-u|--all|\.|[\w./-]*\.(?:md|txt|example|gitignore|py|[cm]?[jt]sx?|go|rs|java|rb|php|cs|cpp|[ch]|css|html)))+"
    rf"|git commit(?: (?:-[aqs]|--(?:all|quiet|signoff)|(?:-m|-am|--message) {_MESSAGE}))+"
    rf"|cd {_WORD})(?: *2> *(?:/dev/null|\$null|&1))?"
)
_HARMLESS = rf"\s*{_HARMLESS_STEP}(?:\s*(?:&&|\|\||;|\n)\s*{_HARMLESS_STEP})*\s*\Z"
SHELL_SECRETS = (
    rf"\A(?!{_HARMLESS})[\s\S]*?(?P<part>{_START}(?:{_spelled(name for name in SECRET_NAMES if name not in _WORDS)}){_END}"
    rf"|(?:(?<=[/\\])|{_OPENS}(?:[^;&|\n]*[\s\"'])?)(?:{_spelled(_WORDS)}){_END})"
)

# Deleting files or work, wherever a command starts: named in a question that is about another part of the same line.
_DELETES = (
    r"(?:(?:rm|rmdir|rd|del|erase|unlink|shred|remove-item|ri)\s"
    r"|git\s+(?:rm|clean|reset\s+--hard|branch\s+(?:-d|--delete)|tag\s+-d|stash\s+(?:drop|clear)|push\s+\S*\s*--delete)\b"
    r"|find\s[^;&|\n]*-delete\b)[^;&|\n]*"
)

# Commands that send work to others. They count where a command starts, also inside a longer line, and behind programs
# that only start another one, such as sudo -E, env A=b, npx, bash -lc "..., powershell -Command "... or cmd /c.
_OPTIONS = r"(?:\s+-\S+(?:\s+[\w./:=@]+)?)*"
_STARTS_ANOTHER = (
    r"(?:(?:then|do|else|if|while|until|!|exec|command|time|nohup|nice|winpty|env|sudo|doas|timeout|xargs|wsl|npx|bunx"
    rf"|(?:pnpm|yarn|npm)\s+(?:dlx|exec)){_OPTIONS}\s+(?:\d+\w?\s+)?"
    r"|\w+=\S*\s+"
    rf"|(?:ba|z|da|k)?sh(?:\.exe)?{_OPTIONS}\s+-\w*c\s+[\"']?"
    rf"|(?:pwsh|powershell)(?:\.exe)?{_OPTIONS}\s+[\"']?"
    r"|cmd(?:\.exe)?\s+//?[ck]\s+[\"']?)"
)
_FOLDER = r"(?:\"[^\"\n]*[\\/]|'[^'\n]*[\\/]|[^\s\"';&|<>()]*[\\/])?"
_COMMAND = (
    r"(?:\A|[;&|({\n`]|\b(?:then|do|else|sudo|exec|time)\s|\s-c\s+[\"'])\s*"
    rf"{_STARTS_ANOTHER}{{0,6}}(?P<command>{_FOLDER}"
)
_EXE = r"(?:\.exe|\.cmd)?[\"']?"
_GIT = rf"git{_EXE}(?:\s+(?:(?:-[cC]|--git-dir|--work-tree)\s+(?:\"[^\"]*\"|'[^']*'|\S+)|--?[\w-]+(?:=\S+)?))*"
# A push or upload that only pretends: nothing but plain words around --dry-run, so that it cannot be the value of
# another option. What such a command prints or runs besides, the model checks like anything else.
_DONE = r"(?=\s*(?:\Z|[;&|\n\"')}]|\d?>))"
_PRETENDS = r"(?!(?:\s+[\w./:@][\w./:@-]*)*\s+--dry-run"
SHARING = _COMMAND + (
    r"(?:"
    rf"{_GIT}\s+(?:subtree\s+|lfs\s+)?push{_PRETENDS}(?:[ \t]+[\w./:@][\w./:@-]*)*{_DONE})"
    rf"|gh{_EXE}\s+(?:pr\s+merge|release\s+(?:create|upload|delete|edit)|workflow\s+run|repo\s+(?:create|delete|edit|sync))"
    rf"|glab{_EXE}\s+(?:mr\s+merge|release\s+create)"
    rf"|(?:npm|pnpm|bun|yarn|uv|poetry|flit|hatch|cargo|lerna|changeset){_EXE}(?:\s+\+\w+)?{_OPTIONS}\s+publish"
    rf"{_PRETENDS}{_DONE})"
    rf"|yarn{_EXE}(?:\s+[^\s;&|]+){{0,8}}?\s+npm\s+publish"
    r"|semantic-release"
    rf"|(?:python\S*\s+-m\s+)?twine{_EXE}\s+upload|gem\s+push|(?:dotnet{_EXE}\s+)?nuget{_EXE}\s+push"
    rf"|(?:docker|podman){_EXE}\s+(?:image\s+|compose\s+)?push|helm{_EXE}\s+(?:push|install|upgrade|uninstall)"
    rf"|kubectl{_EXE}{_OPTIONS}\s+(?:apply|create|replace|patch|delete|scale|set|rollout)"
    rf"|(?:terraform|tofu){_EXE}\s+(?:-chdir=\S+\s+)?(?:apply|destroy)|pulumi\s+(?:up|destroy)|cdk\s+(?:deploy|destroy)"
    r"|vercel(?:@\S+)?(?=\s+(?:deploy|--prod)|\s*(?:\Z|[;&|]))"
    r"|(?:netlify|firebase|fly|flyctl|wrangler|serverless|sls|eb|gcloud)(?:@\S+)?(?:\s+\w+)?\s+deploy"
    r")(?![\w-])(?!\s+--help\b))"
)


_DELETION = re.compile(
    rf"(?:\A|[;&|({{\n`]|\s-exec\s)\s*{_STARTS_ANOTHER}{{0,6}}(?P<command>{_DELETES})", re.IGNORECASE
)


def deletions_at(command: str) -> list[tuple[int, str]]:
    """The parts of a command that delete something, as far as their names say so, and where each starts."""
    return [(hit.start("command"), hit["command"].strip(" )}`\"'")) for hit in _DELETION.finditer(command)]


def deletions(command: str) -> list[str]:
    return [text for _, text in deletions_at(command)]
