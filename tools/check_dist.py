"""Check built packages in dist/ for private material and required files.

Used by CI and the release workflow: python tools/check_dist.py dist
"""

import sys
import tarfile
import zipfile
from pathlib import Path

BANNED = (".env", "train-model/", ".codex/", ".claude/", "docs/", ".cache/", "legacy/", ".firewall/", ".sqlite3")
WHEEL_REQUIRED = ("templates/starter-policy.md", "plugin/index.mjs")


def names(path):
    if path.suffix == ".whl":
        return zipfile.ZipFile(path).namelist()
    with tarfile.open(path) as archive:
        return archive.getnames()


def main(folder):
    packages = sorted(Path(folder).glob("*.whl")) + sorted(Path(folder).glob("*.tar.gz"))
    if not packages:
        sys.exit(f"No packages found in {folder}")
    for package in packages:
        files = names(package)
        leaked = [n for n in files if any(b in n for b in BANNED)]
        if leaked:
            sys.exit(f"{package.name} contains private material: {leaked}")
        if package.suffix == ".whl":
            missing = [r for r in WHEEL_REQUIRED if not any(n.endswith(r) for n in files)]
            if missing:
                sys.exit(f"{package.name} is missing {missing}")
            metadata = next(n for n in files if n.endswith(".dist-info/METADATA"))
            page = zipfile.ZipFile(package).read(metadata).decode("utf-8")
            if "# Coding Agent Firewall" not in page or "](documentation/" in page:
                sys.exit(f"{package.name}: the README is missing, or has links that do not work on PyPI")
        print(f"{package.name}: {len(files)} files checked")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "dist")
