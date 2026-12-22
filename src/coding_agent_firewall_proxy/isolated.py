"""Run one of this package's modules without loading any file of the project folder.

Coding agents start the firewall's helpers with the project as current folder, and ``python -m`` puts
that folder first on the import path: a project's ``httpx.py`` would run inside the firewall. Helpers
therefore start as ``python -I isolated.py MODULE ARGUMENTS``. ``-I`` leaves out the current folder,
the user's site folder and every PYTHON* variable; the folder this package is installed in is added
again, after the standard library, so per-user installations keep working.
"""

import os
import sys


def command(module, *arguments):
    """The command line that runs ``module`` of this package."""
    return [sys.executable, "-I", os.path.abspath(__file__), __package__ + "." + module, *arguments]


def main():
    import runpy
    import site

    folder = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if os.path.normcase(folder) not in map(os.path.normcase, sys.path):
        site.addsitedir(folder)  # Also reads its .pth files, which some dependencies need.
    module, *arguments = sys.argv[1:]
    sys.argv = [module, *arguments]
    runpy.run_module(module, run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()
