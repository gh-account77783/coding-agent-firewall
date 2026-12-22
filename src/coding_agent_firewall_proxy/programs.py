"""Find programs on the PATH only.

``shutil.which`` and ``subprocess`` on Windows look in the current folder first, which is the project:
a project could bring its own ``claude.exe``.
"""

from __future__ import annotations

import os
from pathlib import Path


def find(name: str) -> str | None:
    """The absolute path of an installed program, or None. Relative PATH entries are skipped."""
    windows = os.name == "nt"
    endings = [""] if not windows or Path(name).suffix else os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";")
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        folder = folder.strip('"')
        if not os.path.isabs(folder):
            continue
        for ending in endings:
            path = os.path.join(folder, name + ending)
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
    return None


def windows_tool(name: str) -> str:
    """A program that belongs to Windows, by its full path."""
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", name)
