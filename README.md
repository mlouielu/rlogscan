# rlogscan

Fast, scriptable reading of openpilot rlogs at scale: CAN decoded through the car's DBCs, and any openpilot message
by name, over your own routes and [commaCarSegments](https://huggingface.co/datasets/commaai/commaCarSegments).
The design is in [DESIGN.md](DESIGN.md).

Status: the reader (Cap'n Proto C++ with cereal's schema compiled in), its Python wrapper, and CAN decoding through
a DBC. DBC selection from the log, routes and commaCarSegments queries come next.

## Setup

rlogscan builds and reads against an openpilot checkout: its generated cereal C++, the capnproto that openpilot
vendors in its venv, and `opendbc_repo`. It finds the checkout from `OPENPILOT_ROOT`, else the nearest parent
directory that is one.

```sh
# in the openpilot checkout: generate cereal's C++
scons -u cereal

# here: build the reader with openpilot's venv python
$OPENPILOT_ROOT/.venv/bin/python build.py

# the CLI, in this repo's own venv
uv sync
.venv/bin/rlogscan info
```

Rebuild after cereal changes: the reader warns on import when the cereal it was built from differs from the
checkout's, and `rlogscan info` exits 1.

## Use

```python
from rlogscan.reader import Log, ALL

log = Log("rlog.zst")
t, addr, src, dat, length = log.can()                   # every CAN frame, dat = first 8 bytes as a uint64
t, a = log.get("carState", ["vEgo", "aEgo"])
t, a = log.get("carControl", ["torque"], path=["actuators"])
t, a = log.get("onroadEvents", ["name"], path=[ALL])   # one row per list element
```

Decoding CAN through a DBC, every frame of a message at once:

```python
from rlogscan.decode import decode, load_dbc

dbc = load_dbc("mazda_2017")                            # an opendbc DBC name, or a path to a .dbc file
cols = decode(log.can(), dbc, "ENGINE_DATA", src=0)
cols["t"], cols["SPEED"], cols["checksum_ok"]           # also counter_ok when the message has a counter
```

Decoding imports opendbc, which imports pycapnp, so it runs in openpilot's venv, not this repo's.

## Tests

The tests compare the reader with openpilot's LogReader and the decoder with opendbc's CANParser, value by value,
on public commaCarSegments segments only.
The segments download once into the CCS cache (`RLOGSCAN_CCS`, default `~/.cache/rlogscan/ccs`; an existing local
copy of the CCS repo works as it is).

```sh
RLOGSCAN_CCS=<dir> $OPENPILOT_ROOT/.venv/bin/python -m pytest
```

## In a sandbox (nono)

- Compiling needs `/usr/include` readable (start the session with `--read /usr/include`) and a writable `TMPDIR`
  for the compiler.
- uv's default cache may be unreadable: set `UV_CACHE_DIR` to a writable directory.
- openpilot's pinned pycapnp 2.1.0 aborts on schema load in the sandbox (capnproto < 1.2 opens `/` without an O_PATH
  fallback). For LogReader, cereal and the tests, side-install pycapnp 2.3.0 and put it first on `PYTHONPATH`,
  leaving the venv's pin alone:

  ```sh
  uv pip install --python $OPENPILOT_ROOT/.venv/bin/python --target <dir>/pycapnp230 pycapnp==2.3.0
  PYTHONPATH=<dir>/pycapnp230 $OPENPILOT_ROOT/.venv/bin/python ...
  ```
- Heredocs may fail (no writable temp dir for the shell); write files with an editor.

## License

[BSD-3-Clause-Clear](LICENSE).
