"""Everything is configured in pyproject.toml; this only prepares the README for PyPI.

The README's pictures use paths inside the project, so they show on GitHub and in editors. PyPI has no
such files, so there the links have to be complete.
"""

from pathlib import Path

from setuptools import setup

IMAGES = "https://raw.githubusercontent.com/gh-account77783/coding-agent-firewall/master/documentation/images/"

readme = (Path(__file__).parent / "README.md").read_text(encoding="utf-8")
setup(
    long_description=readme.replace("](documentation/images/", f"]({IMAGES}"),
    long_description_content_type="text/markdown",
)
