# Working on rlogscan

For *using* rlogscan, see `skills/rlogscan/SKILL.md` and the README. This file is for changing it.

## Layout

- `rlogscan/csrc/rlog_capnp.cc`: the Cap'n Proto reader, with cereal's schema compiled in, behind a ctypes C ABI.
  - `rlog_abi()` must match `ABI` in `rlogscan/reader.py`. Bump both together when the ABI changes.
  - `rlogscan build` (`rlogscan/build.py`) compiles it into `rlogscan/_rlog_capnp.so`, with the hashes of the cereal
    C++ and of `csrc/` it was built from, and the openpilot it was built against: a reader built here warns when either
    hash changes, and `rlogscan info` exits 1. The PyPI wheels include a prebuilt reader,
    compiled against an openpilot release (`--shipped`, by `.github/workflows/wheels.yml`), which warns only when
    its source changed.
- `rlogscan/env.py`: which openpilot: a checkout (`OPENPILOT_ROOT`, `set_openpilot`, a parent directory), else what the
  wheel bundles in `rlogscan/_vendor/`: openpilot v1.0's opendbc, copied by `rlogscan build --shipped` from the
  checkout the prebuilt reader is compiled against. `_vendor/` is git-ignored and kept out of the sdist.
- `rlogscan/reader.py`: `Log` (span, get, text, can), and `Frames`.
- `rlogscan/decode.py`: DBC loading, cached by the sha256 of the text, and numpy decoding with opendbc's bit
  semantics. Also the checksum and counter checks.
  - A DBC can be given inline, as text or a dict of messages (`inline_dbc`): held in memory as `inline:<sha256>`,
    which `dbc_text` resolves as it does a name or a path. `bits_dbc` (`--bits`) is the one-message case.
  - `raw`: a message's frames as bytes, no DBC.
- `rlogscan/dbcs.py`: which DBCs decode which bus, from carParams through the car port's own CAN parsers, or from
  overrides.
- `rlogscan/route.py`: `Segment` and `Route` (`msg`, `event`, and by address with no DBC, `raw` and `bits`). `table.py`:
  `Table` (`where`, `runs`, `asof`).
- `rlogscan/ccs.py`, `carsegments.py`: commaCarSegments download via huggingface_hub, `CarSegments`, `map`, `check`.
- `rlogscan/plot.py`: the self-contained HTML timeline (panels of `Series`), used by `plot`.
- `rlogscan/stopgo.py`: stops from carState and their chain of milestones (`describe`); a brand's rows and
  milestones are data in `BRAND_ROWS` and `BRAND_MILESTONES`. `rlogscan/cards.py`: the stopgo page, a card per stop.
- `rlogscan/cli.py`: the click CLI. Each command is a thin layer over the Python API.
- `docs/`: the user docs, Markdown pages built by Sphinx (MyST, Furo) and published to GitHub Pages from main.
  `docs/api.md` is the API reference, by autodoc from the docstrings. The README keeps only the essentials and links
  there. Outputs shown in the docs are real, from the public segment `ffb6de6f9b0bfadf/0000000a--5aa760d83e/20`
  against upstream openpilot: rerun them when a command's output changes.
- `bench/vs_logreader.py`: LogReader (and CANParser) against rlogscan, timed and checked to agree; the README's
  benchmark table is its output on 100 CX-5 segments.
- `.github/workflows/`: `test.yml` (the tests and ruff against upstream openpilot master), `docs.yml` (the docs, to
  Pages from main), `wheels.yml` (on every push and pull request: a wheel per platform by `.github/release-wheel.sh`,
  each tried in a fresh venv, and the sdist) and `workflow.yml` (the PyPI release, on a `v*` tag only: it calls
  `wheels.yml`, then publishes by trusted publishing). PyPI's trusted publisher names `workflow.yml` and the `pypi`
  environment: don't rename either, and keep publishing in it.

## Build and test

```sh
uv run rlogscan build                             # the reader; rerun after cereal or csrc/ changes
uv sync --group test
RLOGSCAN_CCS=<dir> .venv/bin/python -m pytest     # downloads the CCS segments the tests use, once
$OPENPILOT_ROOT/.venv/bin/ruff check .            # indent 2, line length 120
uv sync --group docs && .venv/bin/sphinx-build -W docs docs/_build   # the docs, warnings as errors
```

## Release

1. Bump `version` in `pyproject.toml` (and `rlogscan/__init__.py`'s `__version__`), merge develop into main.
2. Push main, and wait for `wheels.yml` to build and try every wheel.
3. Tag `v<version>` on main and push the tag: `workflow.yml` builds them again and publishes to PyPI. A version is
   never reusable.

To ship a reader against a newer openpilot release, change `OPENPILOT_REF` in `wheels.yml`.

## Rules

- **Tests use public commaCarSegments segments only,** never anyone's own drives. Pick fixtures from the CCS
  index. Compare against openpilot's LogReader and opendbc's CANParser wherever a reference exists.
- **Tests pass on upstream openpilot master,** which CI builds against. A signal only a fork's DBC has is tested
  behind `in_dbc` (tests/conftest.py), with the missing case checked too; never make it a hard expectation.
- **Comments stand on their own:** no references to prototypes or scratch work outside the repo. Match the
  surrounding style: docstrings say what a function gives, in prose, and the module docstrings open with usage.
- **No default download paths:** CCS goes only where `root=` or `RLOGSCAN_CCS` says. Nothing goes under
  `~/.cache`.
- **No option is silently ignored:** an option that doesn't apply to a query is a usage error. Errors the user
  can fix are one line (`friendly` in cli.py), never a traceback.
- **Dependencies:** runtime ones go in `[project]`, test-only ones in the `test` dependency group, the docs' in
  `docs`. `uv.lock` is committed.
- **A DBC is a name, a path, text or a dict, everywhere:** anything new that takes one goes through `dbcs._names` or
  `decode.dbc_text`, so inline DBCs work there too.
- **Every public class and function has a docstring:** autodoc leaves undocumented ones out of the API reference.
  Docstrings are reStructuredText there: quote `|` and a word ending in `_` as code (double backticks).
- **The README is read on GitHub and PyPI:**
  - Its links are absolute (to the docs site or GitHub).
  - Its code blocks stay within 80 characters a line; wrap commands with `\`.
  - The outputs it shows are real: run the commands with the wheel as pip installs it, with no checkout.
- **Git flow, done by hand:**
  - Branches are `main`, `develop` and `feature/<name>` off develop.
  - Merge with `git merge --no-ff`, then delete the feature branch.
  - Commits are atomic. Messages are wrapped at 72 columns and say why, not only what.
- **License:** BSD-3-Clause-Clear.
- **DESIGN.md** is local and git-ignored. Don't commit it.

## Sandbox (nono)

- Heredocs may fail: write files with an editor, and commit with `git commit -F <file>`.
- Set `TMPDIR` and `UV_CACHE_DIR` to writable directories. Without a writable `TMPDIR`, pytest's
  `pytest-of-<user>/` lands in the repo.
- Compiling needs `/usr/include` readable (start the session with `--read /usr/include`).
- capnproto before 1.2 opens `/` without an O_PATH fallback, and the sandbox denies it. So openpilot's pinned pycapnp
  2.1 aborts on schema load: decode and test with this repo's venv (pycapnp >= 2.3). capnpc does the same, so
  generating cereal's C++ in `rlogscan build` fails in the sandbox; build cereal with scons outside it, or let CI do
  it. Leave openpilot's pin alone: the device's Python ships in AGNOS.
- Process pools need `/dev/shm`, which the sandbox denies. Parallel work uses threads; the reader and zstd release
  the GIL.
- In a double-quoted shell command, backticks run.
