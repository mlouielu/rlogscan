"""Sphinx configuration: the pages are Markdown (MyST), the theme Furo, the API reference from the docstrings.

  uv sync --group docs
  .venv/bin/rlogscan build                  # the API reference imports the reader
  .venv/bin/sphinx-build -W docs docs/_build
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # the API reference imports this checkout's rlogscan

project = "rlogscan"
author = "Louie Lu"
copyright = "2026, Louie Lu"

extensions = ["myst_parser", "sphinx.ext.autodoc"]
source_suffix = {".md": "markdown"}
myst_heading_anchors = 3  # links to sections, as GitHub renders them
exclude_patterns = ["_build"]
autodoc_member_order = "bysource"
autodoc_typehints = "description"

html_theme = "furo"
html_title = "rlogscan"
