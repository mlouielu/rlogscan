# rlogscan

Read openpilot rlogs fast and at scale: CAN decoded through the car's own DBCs, any openpilot message by name, over
your routes or thousands of [commaCarSegments](https://huggingface.co/datasets/commaai/commaCarSegments) at once,
from the command line or Python.

## Quick start

With an openpilot checkout at `~/openpilot` (see [Build and install](#build-and-install) for the details):

```sh
export OPENPILOT_ROOT=~/openpilot RLOGSCAN_CCS=~/ccs   # the checkout; where commaCarSegments downloads go
uv sync
uv pip install --python .venv comma-deps-capnproto
.venv/bin/python build.py --gen-cereal
source .venv/bin/activate

rlogscan ccs download MAZDA_CX5_2022 --n 1 --seed 0     # one public CX-5 segment
rlogscan check ccs:MAZDA_CX5_2022 --msg CRZ_CTRL --src 0 --no-download   # rate, gaps, each signal's values
SEG=$(rlogscan ccs segments MAZDA_CX5_2022 --present --path | head -1)
rlogscan dump $SEG --msg ENGINE_DATA --src 0 --field SPEED | head    # CSV: segment, t, src, SPEED
```

Your own drive works the same way: `rlogscan dump /path/to/<route> --event carState --field vEgo`.

## Prerequisites

- Linux (x86_64 or aarch64), git, a C++17 compiler (`g++` or `clang++`)
- Python 3.12 or newer and [uv](https://docs.astral.sh/uv/)
- An [openpilot](https://github.com/commaai/openpilot) checkout with its `opendbc_repo` submodule. rlogscan reads with
  its cereal schema, DBCs and car ports, so a fork works too: see [Which openpilot](#which-openpilot).
- For commaCarSegments: network access to Hugging Face (no account needed) and a directory to download into. It has
  no default: set `RLOGSCAN_CCS` or pass `--root`.

## Build and install

rlogscan finds the checkout from `OPENPILOT_ROOT`, else the nearest parent directory that is one. Building compiles
the reader (`rlogscan/_rlog_capnp.so`) from cereal's generated C++ and the capnproto that openpilot vendors.

**Without building openpilot** (a fresh clone, as CI does):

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

**In an openpilot you already build** (its venv has capnproto, and scons generates cereal's C++):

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

No rebuild is needed for DBC changes (DBCs are read at run time, and an edited one is re-read), for opendbc's Python
or rlogscan's. One build serves one cereal: to use two checkouts side by side, use a git worktree of rlogscan for
each.

## How-to

### Name what to read

Every command takes a target:

| Target | Example |
|---|---|
| a route in the device layout, `<route>--<n>/rlog.zst` | `logs/00000001--abcdef0123` |
| a route or segment in the CCS layout, `<route>/<n>/rlog.zst` | `$RLOGSCAN_CCS/segments/<dongle>/<route>` |
| one rlog | `.../rlog.zst` |
| a commaCarSegments platform, or several | `ccs:MAZDA_CX5_2022`, `ccs:MAZDA_CX5_2022,MAZDA_CX9_2021` |

`rlogscan <command> --help` lists each command's options.

### Read a CAN message or an openpilot event

```sh
R=logs/00000001--abcdef0123
rlogscan dump $R --msg CRZ_INFO --src 0 --field ACCEL_CMD --out accel.csv   # a message by name, on bus 0
rlogscan dump $R --msg 0x21b --src 0                                        # by address: every signal
rlogscan dump $R --event carState --field vEgo --field aEgo                 # any openpilot event
```

Without `--src`, a message comes from every bus it's on. src 128 + n is a frame openpilot sent on bus n.

### Keep only some rows: `--where`

A Python expression over the columns, evaluated by numpy one column at a time. It looks like SQL's WHERE, but
isn't:

```sh
rlogscan dump $R --msg ENGINE_DATA --src 0 --where "(SPEED > 5) & (PEDAL_GAS == 0)"
```

| SQL | `--where` |
|---|---|
| `SPEED = 0` | `SPEED == 0` |
| `A = 1 AND B > 5` | `(A == 1) & (B > 5)`: `&` `\|` `~`, and each comparison in brackets |
| `X IN (1, 3)` | `np.isin(X, [1, 3])` |
| `X IS NULL` | `np.isnan(X)` |
| `ABS(X) > 2` | `np.abs(X) > 2` |

`t`, `segment` and `src` are columns too. The expression runs as your own Python code, so only use your own.

### Find when something held, and for how long

```sh
rlogscan runs $R --msg CRZ_CTRL --src 0 --where "CRZ_ACTIVE == 1"   # each stretch: segment, start in it, duration
```

### Join another message's latest values

```sh
rlogscan dump $R --msg CRZ_CTRL --src 0 --with CAM_LANEINFO@2:LINE_VISIBLE --max-age 0.6 --where "LINE_VISIBLE == 0"
```

Each row gets the latest `LINE_VISIBLE` from bus 2 at or before it, and its age. It gets NaN when there was none
within `--max-age`. A name that clashes needs a prefix: `--with cam=CAM_LANEINFO@2:...`.

### Check a message across a platform

```sh
rlogscan check $R --msg CRZ_INFO --src 0                          # Markdown: Hz, gaps, checksums, counters, values
rlogscan check ccs:MAZDA_CX5_2022 --msg CRZ_INFO --src 0          # every segment; --n 200 --seed 0 to sample
rlogscan check ccs:MAZDA_CX5_2022 --msg CRZ_INFO --no-download    # only the segments already there
```

### Work with commaCarSegments

```sh
rlogscan ccs list cx5                           # platforms: segments, routes, dongles, how many downloaded
rlogscan ccs show MAZDA_CX9_2021 --size         # what it holds; seconds, events, frames of those downloaded
rlogscan ccs show <dongle> --routes             # a platform, dongle, route or segment; --markdown to paste
rlogscan ccs segments <dongle/route> --missing  # names, one per line; --path for local paths
rlogscan ccs download MAZDA_CX9_2021 --n 20 --seed 0   # what isn't there yet; rerun to retry failures
```

The index is checked once a day (`--refresh` checks now). Sizes and each log's stats are cached under the root. An
existing read-only copy of the dataset works through a writable root that links to it:
`mkdir root && ln -s /copy/segments root/segments`.

### Compare two DBCs, or test a DBC change

```sh
D="--dbc 0=mazda_2017 --dbc 0=mazda_radar"                 # both DBCs on bus 0
rlogscan compare $R --msg 0x361 --src 0 $D --dbc mazda_2017 --dbc mazda_radar   # the frames side by side, CSV
rlogscan compare ccs:MAZDA_CX5_2022 --msg 0x361 --src 0 $D --dbc mazda_2017 --dbc mazda_radar   # Markdown
rlogscan check ccs:MAZDA_CX5_2022 --msg CRZ_INFO --dbc pt=/path/to/branch/mazda_2017.dbc       # a DBC under test
```

By default each bus is decoded with the DBCs the car's port picks from the log's carParams. `--dbc role=path` (pt,
radar, ...) replaces one of them, and `--dbc bus=name` sets a bus's outright. When two selected DBCs define an
address differently, name the one to use (`--dbc mazda_radar`).

### Look at it in a browser

```sh
rlogscan plot $R --msg CRZ_CTRL@0:CRZ_ACTIVE --msg ENGINE_DATA@0:SPEED,PEDAL_GAS --out t.html   # one timeline
rlogscan stopgo $R --out stops.html   # a card per stop: who held the car, who asked to go, each step timed
```

`stopgo` charts the launch `--after` 25 s past the go, or up to the next stop, with each party's cruise state as a
row. It works on a CCS segment too, taking the stops from CAN.

### Use it from Python

```python
from rlogscan.route import Route

r = Route("logs/00000001--abcdef0123")                  # or Route([rlog, ...]), Route(..., dbc={"pt": "x.dbc"})
tab = r.msg("CRZ_INFO", src=0)                          # t, segment, src, a column per signal (+ checksum_ok...)
r.event("carState", ["vEgo", "aEgo"])
runs = tab.where("ACC_ACTIVE == 1").runs()              # segment, src, start, end, duration, rows, start_in_segment
crz = r.msg("CRZ_CTRL", src=0).asof(r.msg("CAM_LANEINFO", src=2), ["LINE_VISIBLE"], max_age=0.6)
tab.meta["dbc"]                                         # the DBCs used: name, file, sha256, why
```

A whole platform, in parallel (8 threads):

```python
from rlogscan.carsegments import CarSegments

cx5 = CarSegments("MAZDA_CX5_2022", n=200, seed=0)     # all of them without n; several platforms as a list
cx5.download()                                          # {segment: error}; files already there are skipped
results, errors = cx5.map(lambda seg: len(seg.frames.t))   # any fn(Segment)
print(cx5.check("CRZ_INFO", src=0).markdown())          # all 3,000 CX-5 segments in about 15 s
```

One log at a time, underneath:

```python
from rlogscan.reader import ALL, Log
from rlogscan.decode import decode, load_dbc

log = Log("rlog.zst")
t, addr, src, dat, length = log.can()                   # every CAN frame, dat = first 8 bytes as a uint64
t, a = log.get("carControl", ["torque"], path=["actuators"])
t, a = log.get("onroadEvents", ["name"], path=[ALL])    # one row per list element
cols = decode(log.can(), load_dbc("mazda_2017"), "ENGINE_DATA", src=0)   # cols["t"], cols["SPEED"]
```

### Coming from LogReader

The same answers as openpilot's LogReader and opendbc's CANParser, value for value (the tests check this), as
numpy arrays. LogReader turns every message into a Python object and you filter them. rlogscan reads only the
fields you ask for, in C++, and decodes all of a message's frames at once.

An event's field:

```python
# LogReader
from openpilot.tools.lib.logreader import LogReader

lr = list(LogReader("rlog.zst"))
v_ego = [(m.logMonoTime * 1e-9, m.carState.vEgo) for m in lr if m.which() == "carState"]

# rlogscan
from rlogscan.reader import Log

t, a = Log("rlog.zst").get("carState", ["vEgo"])        # t in seconds; a[:, 0] is vEgo
```

A CAN signal:

```python
# LogReader + CANParser
import math
from opendbc.can.parser import CANParser

frames = [(m.logMonoTime, [(c.address, c.dat, c.src) for c in m.can]) for m in lr if m.which() == "can"]
cp = CANParser("mazda_2017", [("ENGINE_DATA", math.nan)], 0)
cp.update(frames)
speed = cp.vl_all["ENGINE_DATA"]["SPEED"]               # the values, without their times

# rlogscan
from rlogscan.route import Route

tab = Route(["rlog.zst"]).msg("ENGINE_DATA", src=0)     # the DBC picked from carParams, as the car's port does
tab["t"], tab["SPEED"]                                  # and checksum_ok, counter_ok where the DBC has them
```

On one CX-5 segment: the event field takes 0.10 s with LogReader and 0.014 s with rlogscan. The CAN signal takes
0.50 s with LogReader and CANParser, 0.06 s through `Route` (DBC selection included), and 0.011 s with
`Log.can()` and `decode`. LogReader is still the tool for routes by name from comma connect, and for whole message
objects.

### Which openpilot

rlogscan decodes with the DBCs, car ports and cereal schema of the checkout it reads against. Point it at a fork
and the fork's extra signals are there; point it at upstream and they aren't. CI tests against upstream master.
Against a checkout whose DBCs lack a signal:

- A query of the signal fails in one line (`no signal ...; there are ...`) that lists the ones the DBC has.
- `stopgo` drops the rows and steps it can't fill, and lists them in the page's notes (`not in the DBC: ...`).
- The DBCs come from the port. Upstream's Mazda platforms select no radar DBC, so the radar's tracks need it named
  by bus: `--dbc 0=mazda_2017 --dbc 0=mazda_radar`.

### Quieten warnings

A DBC whose signals run past their message is warned of once per DBC. `rlogscan -q`, or `RLOGSCAN_QUIET=1` (which
the Python API heeds too), silences it.

### Use it from an LLM agent

`skills/rlogscan/SKILL.md` is a skill in the Agent Skills format: which tool answers which question, and the traps.
Link it in, e.g. `ln -s $PWD/skills/rlogscan ~/.claude/skills/rlogscan`. `AGENTS.md` is for working on rlogscan
itself.

## Tests

The tests compare the reader with openpilot's LogReader and the decoder with opendbc's CANParser, value by value, on
public commaCarSegments segments only. The segments (about 19 MB) download once into `RLOGSCAN_CCS`.

```sh
uv sync --group test
RLOGSCAN_CCS=<dir> .venv/bin/python -m pytest
```

`.github/workflows/test.yml` runs them and ruff on each push and pull request, and weekly, against a shallow clone of
upstream openpilot master.

## License

[BSD-3-Clause-Clear](LICENSE).
