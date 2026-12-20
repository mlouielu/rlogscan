"""Sphinx configuration: the pages are Markdown (MyST), the theme Furo.

  uv sync --group docs
  .venv/bin/sphinx-build -W docs docs/_build
"""
project = "rlogscan"
author = "Louie Lu"
copyright = "2026, Louie Lu"

extensions = ["myst_parser"]
source_suffix = {".md": "markdown"}
myst_heading_anchors = 3  # links to sections, as GitHub renders them
exclude_patterns = ["_build"]

html_theme = "furo"
html_title = "rlogscan"
