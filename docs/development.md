# Development

`AGENTS.md` in the repository has the layout, the rules and the sandbox notes for changing rlogscan.

## Tests

The tests compare the reader with openpilot's LogReader and the decoder with opendbc's CANParser, value by value, on
public commaCarSegments segments only. The segments (about 19 MB) download once into `RLOGSCAN_CCS`; an existing
copy of the dataset in its `segments/<dongle>/<route>/<segment>/rlog.zst` layout works as it is.

```sh
uv sync --group test
RLOGSCAN_CCS=<dir> .venv/bin/python -m pytest
ruff check .
```

The tests check only what upstream's DBCs define. Where a fork's DBC adds a signal a test reads, it checks that
too.

## CI

`.github/workflows/test.yml` builds the reader against a shallow clone of upstream openpilot master (`rlogscan
build` generates cereal's C++, no openpilot build), then runs the tests and ruff. It runs on each push and pull
request, and weekly, since upstream moves without a push here. The segments are cached between runs.

## These docs

Markdown pages in `docs/`, built by Sphinx with MyST and the Furo theme:

```sh
uv sync --group docs
.venv/bin/sphinx-build -W docs docs/_build    # then open docs/_build/index.html
```

`.github/workflows/docs.yml` builds them on each push and pull request, and publishes them to GitHub Pages from
`main`.

## For LLM agents

`skills/rlogscan/SKILL.md` is a skill in the Agent Skills format for using rlogscan from another project: which tool
answers which question, and the traps. Link it in, e.g. `ln -s $PWD/skills/rlogscan ~/.claude/skills/rlogscan`.
