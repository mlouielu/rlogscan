# rlogscan

Fast, scriptable reading of openpilot rlogs at scale: CAN decoded through the car's DBCs, and any openpilot message
by name, over your own routes and [commaCarSegments](https://huggingface.co/datasets/commaai/commaCarSegments).

Status: routes, with CAN decoded through each segment's DBCs (chosen from the log, or overridden) and any openpilot
event, as tables with where / runs; a platform's commaCarSegments mapped in parallel and checked message by message;
underneath, the reader (Cap'n Proto C++ with cereal's schema compiled in) and the decoder; and a CLI for all of it.

## Setup

rlogscan builds and reads against an openpilot checkout: its generated cereal C++, the capnproto that openpilot
vendors in its venv, and `opendbc_repo`. It finds the checkout from `OPENPILOT_ROOT`, else the nearest parent
directory that is one.

```sh
# in the openpilot checkout: generate cereal's C++
scons -u cereal

# here: build the reader with openpilot's venv python
$OPENPILOT_ROOT/.venv/bin/python build.py
# or, for a checkout that was never built: generate cereal's C++ here, with any python that has the capnproto
# package openpilot vendors (pip install comma-deps-capnproto)
python build.py --gen-cereal

# the CLI, in this repo's own venv
uv sync
.venv/bin/rlogscan info
```

Rebuild after cereal changes: the reader warns on import when the cereal it was built from differs from the
checkout's, and `rlogscan info` exits 1.

### Which openpilot

rlogscan decodes with the DBCs, car ports and cereal schema of the checkout it reads against, so a fork's extra
signals and fields are there when you point it at the fork, and not otherwise. CI tests against upstream
[openpilot master](https://github.com/commaai/openpilot). Against a checkout whose DBCs lack a signal:

- A query of the signal fails in one line (`no signal ...; there are ...`), listing the ones the DBC has.
- `stopgo` drops the rows and milestones it can't fill and lists them in the page's notes (`not in the DBC:
  EPB.HOLD_STATE`). On upstream's `mazda_2017.dbc` that is the body's hold state and the radar's stop bits and
  unlatch pulse: the cards keep the car's own milestones and the CAN rows the DBC has.
- The DBCs come from the port: upstream's Mazda platforms select no radar DBC, so the radar's tracks need it named,
  e.g. `--dbc 0=mazda_2017 --dbc 0=mazda_radar`.

## Command line

```sh
R=logs/00000001--abcdef0123                                        # a route: <dir>/<route>, a CCS route directory, or one rlog
rlogscan dump  $R --msg CRZ_INFO --src 0 --where "ACC_ACTIVE == 1" --field ACCEL_CMD --out accel.csv
rlogscan dump  $R --event carState --field vEgo --field aEgo
rlogscan runs  $R --msg CRZ_CTRL --src 0 --where "CRZ_ACTIVE == 1"    # each engagement: segment, start in it, duration
rlogscan check $R --msg CRZ_INFO --src 0                               # Markdown: Hz, gaps, rates, ranges, values

export RLOGSCAN_CCS=/data/ccs                                          # or --root: where CCS segments go
rlogscan ccs list cx5                          # platforms: segments, routes, dongles in the index, downloaded
rlogscan ccs show MAZDA_CX9_2021 --size        # what it holds; seconds, events, CAN frames of those downloaded
rlogscan ccs show <dongle> --routes            # a platform, dongle, route or segment; --markdown to paste
rlogscan ccs segments <dongle/route> --missing # names, one per line (--path for local paths)
rlogscan ccs download MAZDA_CX9_2021 --n 20 --seed 0   # those not there yet; run again to retry failures
                                               # the index is checked once a day (--refresh: now); sizes and
                                               # each log's stats are cached under the root
rlogscan check   ccs:MAZDA_CX5_2022 --msg CRZ_INFO --src 0             # every segment; --n 200 --seed 0 to sample
rlogscan check   ccs:MAZDA_CX5_2022 --msg CRZ_INFO --no-download       # only the segments already there
rlogscan check   ccs:MAZDA_CX5_2022,MAZDA_CX9_2021 --msg CRZ_CTRL --segment <dongle/route/seg>
D="--dbc 0=mazda_2017 --dbc 0=mazda_radar"   # both on bus 0: the port selects no radar DBC
rlogscan compare ccs:MAZDA_CX5_2022 --msg 0x361 --src 0 $D --dbc mazda_2017 --dbc mazda_radar
rlogscan compare $R --msg 0x361 --src 0 $D --dbc mazda_2017 --dbc mazda_radar   # the frames side by side, CSV
rlogscan dump    $R --msg CRZ_INFO --dbc pt=findings.dbc                     # overrides: role=path or bus=name
rlogscan dump    $R --msg CRZ_CTRL --src 0 --with CAM_LANEINFO@2:LINE_VISIBLE --max-age 0.6 --where "LINE_VISIBLE == 0"
rlogscan plot    $R --msg CRZ_CTRL@0:CRZ_ACTIVE --msg ENGINE_DATA@0:SPEED,PEDAL_GAS --out t.html  # a browser timeline
rlogscan stopgo  $R --out stops.html          # a card per stop: who held, who asked to go, each link timed
                                              # (a CCS segment too: stops from CAN, the radar's own bits)
                                              # --after 25: the launch charted 25 s past the go (to the next stop),
                                              # each party's cruise (PCM, radar, openpilot) a row: silent, standby, engaged
```

`dump`, `runs` and a route's `compare` write CSV, `check` and a CCS `compare` Markdown; `rlogscan <command> --help`
for the rest. A DBC whose signals run past their message is warned of once; `rlogscan -q` (or `RLOGSCAN_QUIET=1`,
which the Python API heeds too) silences it.

## Python

A route, its segments in the device layout (`<route>--<n>/rlog.zst`) or the CCS one (`<route>/<n>/rlog.zst`):

```python
from rlogscan.route import Route

r = Route("logs/00000001--abcdef0123")                  # or Route([rlog, ...]), Route(..., dbc={"pt": "x.dbc"})
tab = r.msg("CRZ_INFO", src=0)                          # t, segment, src, a column per signal, checksum/counter_ok
r.msg(0x361, dbc="mazda_radar")                         # by address; dbc= picks when two selected DBCs define it
r.event("carState", ["vEgo", "aEgo"])
runs = tab.where("ACC_ACTIVE == 1").runs()              # segment, src, start, end, duration, rows, start_in_segment
crz = r.msg("CRZ_CTRL", src=0).asof(r.msg("CAM_LANEINFO", src=2), ["LINE_VISIBLE"], max_age=0.6)  # + its age
tab.meta["dbc"]                                         # the DBCs used: name, file, sha256, why
```

A platform's commaCarSegments, downloaded once into a directory you name (`root=` or `RLOGSCAN_CCS`):

```python
from rlogscan.carsegments import CarSegments

cx5 = CarSegments("MAZDA_CX5_2022", n=200, seed=0)       # all of them without n; several platforms as a list
cx5.download()                                          # {segment: error}; present files are skipped
results, errors = cx5.map(lambda seg: len(seg.frames.t))  # any fn(Segment), 8 threads
chk = cx5.check("CRZ_INFO", src=0)                      # all 3093 CX-5 segments in about 15 s
print(chk.markdown())                                   # frames, checksum/counter rates, per-signal ranges, values
```

A read-only local copy of the dataset works through a writable root whose `segments` links to it (the index,
`database.json`, is written to the root): `mkdir root && ln -s /copy/segments root/segments`.

Underneath, one log at a time:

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

Which DBCs decode which bus, from the log's carParams as the car's port reads them, or overridden:

```python
from rlogscan.dbcs import select

sel = select(log)                                       # a CX-5: {0: [mazda_2017], 2: [mazda_2017]}
sel = select(log, dbc={"pt": "findings.dbc"})           # one role replaced, the others still from carParams
sel = select(log, dbc={0: ["mazda_2017"]})              # by bus, carParams not needed
sel.for_src(128)                                        # an echo of a sent frame: bus 0's DBCs
sel.buses[0][0].sha256, sel.buses[0][0].why             # where each DBC came from
```

Decoding and selection import the checkout's opendbc, which imports pycapnp: this repo's venv has it (>= 2.3).

## For LLM agents

`skills/rlogscan/SKILL.md` is a skill (the Agent Skills format) for using rlogscan from another project: which tool
for which question, and the traps. Link it in, e.g. `ln -s $PWD/skills/rlogscan ~/.claude/skills/rlogscan`.
`AGENTS.md` (read by Claude Code through `CLAUDE.md`) is for working on rlogscan itself.

## Tests

The tests compare the reader with openpilot's LogReader and the decoder with opendbc's CANParser, value by value,
on public commaCarSegments segments only.
The segments download once from Hugging Face into the directory `RLOGSCAN_CCS` names, which is required (there is
no default path); an existing local copy of the dataset, in its `segments/<dongle>/<route>/<segment>/rlog.zst`
layout, works as it is. huggingface_hub's own state goes under it too (`.cache/huggingface`), unless `HF_HOME` is set.

```sh
uv sync --group test
RLOGSCAN_CCS=<dir> .venv/bin/python -m pytest
```

`.github/workflows/test.yml` runs the same on each push and pull request, and weekly, against a shallow clone of
upstream openpilot master: `build.py --gen-cereal` builds the reader without building openpilot, and the segments are
cached between runs. The tests check only what upstream's DBCs define; where a fork's DBC adds a signal a test
reads, it checks that too.

## In a sandbox (nono)

- Compiling needs `/usr/include` readable (start the session with `--read /usr/include`) and a writable `TMPDIR`
  for the compiler.
- uv's default cache may be unreadable: set `UV_CACHE_DIR` to a writable directory.
- Without a writable temp dir, Python falls back to the current directory (pytest's `pytest-of-<user>/` lands in
  the repo): set `TMPDIR` to a writable directory.
- openpilot's pinned pycapnp 2.1.0 aborts on schema load in the sandbox (capnproto < 1.2 opens `/` without an O_PATH
  fallback), so use this repo's venv (pycapnp >= 2.3) for decoding and the tests; openpilot's venv only builds the
  reader. Leave its pin alone: the device's Python ships in AGNOS.
- Heredocs may fail (no writable temp dir for the shell); write files with an editor.

## License

[BSD-3-Clause-Clear](LICENSE).
