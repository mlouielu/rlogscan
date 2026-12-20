# Install

## Prerequisites

- Linux (x86_64 or aarch64), git, a C++17 compiler (`g++` or `clang++`)
- Python 3.12 or newer and [uv](https://docs.astral.sh/uv/)
- An [openpilot](https://github.com/commaai/openpilot) checkout with its `opendbc_repo` submodule. rlogscan reads
  with its cereal schema, DBCs and car ports, so a fork works too: see [Which openpilot](openpilot.md).
- For commaCarSegments: network access to Hugging Face (no account needed) and a directory to download into. It
  has no default: set `RLOGSCAN_CCS` or pass `--root`.

## Build

rlogscan finds the openpilot checkout from `OPENPILOT_ROOT`, else the nearest directory above it that is one, so the
simplest place for it is inside the checkout. Building compiles the reader (`rlogscan/_rlog_capnp.so`) from cereal's
generated C++ and the capnproto that openpilot vendors (`comma-deps-capnproto`), in about 5 s.

```sh
cd ~/openpilot
git clone https://github.com/mlouielu/rlogscan
cd rlogscan

# the venv, cereal's C++ if openpilot hasn't been built, then the reader
uv run rlogscan build

# the openpilot checkout, and whether the reader is up to date with it
uv run rlogscan info
```

A fresh openpilot clone works without building openpilot; it needs only its `opendbc_repo` submodule:

```sh
git clone --depth 1 https://github.com/commaai/openpilot.git
git -C openpilot submodule update --init --depth 1 opendbc_repo
```

In an openpilot built with scons, cereal's C++ is already generated, and `rlogscan build` uses it.
`rlogscan build --gen-cereal` regenerates it, `--cxx clang++` builds with clang.

Run the CLI as `uv run rlogscan`, or activate `.venv` and run `rlogscan`. The Python API is the `rlogscan` package in
the same venv.

## When to rebuild

Run `uv run rlogscan build` again when:

| You did | You'll see |
|---|---|
| Pulled or switched openpilot, and cereal's schema changed (`cereal/*.capnp`, opendbc's `car.capnp`) | every command warns `cereal changed since the reader was built (...): run rlogscan build` |
| Pointed `OPENPILOT_ROOT` at another checkout with a different cereal | the same warning |
| Pulled rlogscan, and its reader (`csrc/`) changed | `the reader's source (csrc/) changed since it was built (...): run rlogscan build`, or, when its interface changed, `ImportError: ... is from an older rlogscan: run rlogscan build` |
| Cloned rlogscan fresh | `ImportError: ... is not built: run rlogscan build` |

`rlogscan info` checks all of it: it names what is out of date and exits 1, or says `up to date`. The reader carries
the hashes of the cereal C++ and the `csrc/` it was built from, and compares them with the checkout's.

No rebuild is needed for DBC changes (DBCs are read at run time, and an edited one is re-read), or for changes to
opendbc's Python or rlogscan's. One build serves one cereal: to use two checkouts side by side, use a git worktree
of rlogscan for each.
