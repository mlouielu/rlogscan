# Install

## Prerequisites

- Linux (x86_64 or aarch64), git, a C++17 compiler (`g++` or `clang++`)
- Python 3.12 or newer and [uv](https://docs.astral.sh/uv/)
- An [openpilot](https://github.com/commaai/openpilot) checkout with its `opendbc_repo` submodule. rlogscan reads
  with its cereal schema, DBCs and car ports, so a fork works too: see [Which openpilot](openpilot.md).
- For commaCarSegments: network access to Hugging Face (no account needed) and a directory to download into. It
  has no default: set `RLOGSCAN_CCS` or pass `--root`.

## Build

rlogscan finds the checkout from `OPENPILOT_ROOT`, else the nearest parent directory that is one. Building compiles
the reader (`rlogscan/_rlog_capnp.so`) from cereal's generated C++ and the capnproto that openpilot vendors.

### Without building openpilot

A fresh clone, as CI does:

```sh
git clone --depth 1 https://github.com/commaai/openpilot.git
git -C openpilot submodule update --init --depth 1 opendbc_repo
export OPENPILOT_ROOT=$PWD/openpilot

cd rlogscan
uv sync                                                  # the venv, with the rlogscan command in .venv/bin
uv pip install --python .venv comma-deps-capnproto       # capnproto: its capnpc, headers and libraries
.venv/bin/python build.py --gen-cereal                   # generate cereal's C++ into the checkout, then build
.venv/bin/rlogscan info                                  # the checkout and the build it found
```

### In an openpilot you already build

Its venv has capnproto, and scons generates cereal's C++:

```sh
cd $OPENPILOT_ROOT && scons -u cereal
cd rlogscan
uv sync
$OPENPILOT_ROOT/.venv/bin/python build.py
.venv/bin/rlogscan info
```

Run the CLI as `.venv/bin/rlogscan`, `uv run rlogscan`, or with the venv activated. The Python API is the
`rlogscan` package in the same venv. Build with `--cxx clang++` for clang.

## When to rebuild

Rerun `build.py` (with `--gen-cereal` if that's how you built) when:

| You did | You'll see |
|---|---|
| Pulled or switched openpilot, and cereal's schema changed (`cereal/*.capnp`, opendbc's `car.capnp`) | a warning on import, `cereal changed since the reader was built (...): rerun build.py`, and `rlogscan info` exits 1 |
| Pointed `OPENPILOT_ROOT` at another checkout with a different cereal | the same warning |
| Pulled rlogscan and its reader (`csrc/`) changed | `ImportError: ... is from an older rlogscan: rerun build.py` |
| Cloned rlogscan fresh | `ImportError: ... is not built: run build.py` |

No rebuild is needed for DBC changes (DBCs are read at run time, and an edited one is re-read), or for changes to
opendbc's Python or rlogscan's. One build serves one cereal: to use two checkouts side by side, use a git worktree
of rlogscan for each.
