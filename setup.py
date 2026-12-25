"""Everything is configured in pyproject.toml; this only prepares the README for PyPI.

The README's pictures use paths inside the project, so they show on GitHub and in editors. PyPI has no
such files, so there the links have to be complete. GitHub shows a player for the address of a video that stands on a
line of its own; PyPI cannot play it, so there it becomes a link.
"""

from pathlib import Path
import re

from setuptools import setup

IMAGES = "https://raw.githubusercontent.com/gh-account77783/coding-agent-firewall/master/documentation/images/"

readme = (Path(__file__).parent / "README.md").read_text(encoding="utf-8")
readme = readme.replace("](documentation/images/", f"]({IMAGES}")
video = r"^(https://github\.com/user-attachments/assets/[0-9a-f-]+)$"
setup(
    long_description=re.sub(video, r"[Watch the video (77 seconds)](\1)", readme, flags=re.M),
    long_description_content_type="text/markdown",
)
