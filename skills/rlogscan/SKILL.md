---
name: rlogscan
description: Read openpilot rlogs at scale with rlogscan - CAN messages decoded through the car's DBCs, any openpilot event by name, over a route or a platform's commaCarSegments (CCS). Use when checking what a CAN message or signal does in real drives, testing a DBC change against a fleet of segments, measuring checksum/counter health, finding when a condition holds (runs), joining one message against another (e.g. a radar bit against the camera's latest frame), or reading a message no DBC defines (raw bytes, ad hoc bit fields).
---

# rlogscan

rlogscan decodes rlogs fast: a 60 s segment's CAN in tens of milliseconds, a platform's 3000 CCS segments in
about 15 s. It decodes with opendbc, an openpilot checkout's or the one its wheel bundles, so its values match
openpilot's CANParser bit for bit.
`rlogscan <command> --help` and the repo's README are the reference. This file covers which tool to use, and the
traps.

## Setup facts

- Installed with `pip install rlogscan` (Linux x86_64/aarch64, macOS arm64), it needs nothing else: the wheel
  bundles a prebuilt reader and opendbc, both from openpilot v1.0. Install it in its own venv, never openpilot's:
  it needs pycapnp >= 2.3, and openpilot pins an older one. From a clone, run `<rlogscan>/.venv/bin/rlogscan`.
- To decode with a fork's or a newer openpilot (its extra DBC signals and car ports), point it at the checkout:
  `OPENPILOT_ROOT`, or `rlogscan.set_openpilot(path)` in Python before the first decode (opendbc is imported once
  per process). A clone inside a checkout finds it on its own. A wrong `OPENPILOT_ROOT` is an error.
- `rlogscan info` says which reader and which opendbc are in use, and whether the reader is up to date. Fields a
  checkout's cereal adds after v1.0 need `rlogscan build` (about 5 s, git and a C++17 compiler).
- CCS needs a download directory: `--root DIR`, or `RLOGSCAN_CCS`. There is no default.
  - The directory holds `segments/<dongle>/<route>/<segment>/rlog.zst`, plus `database.json`.
  - For a read-only copy of the dataset, make a writable root whose `segments` symlinks to the copy.
- A `ccs:` target downloads the segments missing from the root first, and says so on stderr. Anything it
  downloads goes through that symlink, into the copy. Pass `--no-download` to read only the segments already
  there.
- commaCarSegments is large: 188 platforms, up to 11,575 segments each, and a whole platform can be gigabytes
  (MAZDA_CX5_2022 is 4.19 GB). Find the platform name with `rlogscan ccs list PATTERN`, check the size first with
  `rlogscan ccs show PLATFORM --size` (it downloads nothing), and sample with `--n 200 --seed 0` unless all of it
  is needed.

## Which tool

| Question | Use |
|---|---|
| A message's values, frame by frame | `rlogscan dump TARGET --msg NAME [--src N] [--field SIG ...] [--where ...]` |
| When a condition holds, and for how long | `rlogscan runs TARGET --msg NAME --where "SIG == 1"` |
| Checksums, counters and signal ranges over many segments | `rlogscan check ccs:PLATFORM --msg NAME --src N` |
| One message against another's latest frame | `--with MSG@SRC:SIG[,SIG] --max-age S`, on dump, runs or check |
| Two DBCs' reading of one message | `rlogscan compare TARGET --msg 0x361 --dbc A --dbc B` |
| Signals over time, for a person to look at | `rlogscan plot ROUTE --msg MSG@SRC:SIG,SIG --event carState:vEgo --out t.html` |
| How stop and go behaved on a drive | `rlogscan stopgo ROUTE --out stops.html [--after 25]` (a CCS rlog.zst too: stops from CAN; the launch charted --after s past the go); in Python `stopgo.describe(stop, stopgo.load(route))` |
| What CCS holds for a car, before or after downloading | `rlogscan ccs list cx5`, `rlogscan ccs show PLATFORM\|DONGLE[/ROUTE[/SEG]] [--routes] [--size]` |
| Fetch CCS segments, or list them for `--segment` | `rlogscan ccs download NAME [--n N --seed S]`, `rlogscan ccs segments NAME [--present\|--missing] [--path]` |
| An openpilot event (carState, controlsState, ...) | `rlogscan dump TARGET --event carState --field vEgo` |
| A message no DBC defines, or bits no signal covers | `rlogscan dump TARGET --msg 0x21d --raw` (bytes in hex), or `--bits 'B1=15\|8@0+'` (DBC notation, on dump and runs); Python `Route.raw`, `Route.bits` |
| Logic the CLI can't express | Python: `CarSegments(...).map(fn)` |

TARGET is any of these:
- A route: `<dir>/<route>` for device logs `<route>--<n>/rlog.zst`, or a CCS route directory.
- One `rlog.zst`.
- `ccs:PLATFORM[,PLATFORM]`, optionally narrowed with `--n 200 --seed 0` (a sample) or `--segment dongle/route/seg`.

## Things that trip agents up

- **src:** a bus number, or 128 + bus for a frame openpilot sent, or 192 + bus for one it rejected. Without
  `--src`, a message comes from every src. On most cars the stock camera's copy is on bus 2 and the car's on bus 0.
- **--where:** numpy over the columns by name. Combine with `&` and `|`, and parenthesize each comparison:
  `"(SPEED > 5) & (ACC_ACTIVE == 0)"`. `and` and `or` fail. `np` is available.
- **--raw and --bits** read by address (`--msg 0x21d`), never a name, and only a frame's first 8 bytes. They work
  on dump and runs, not check or compare, and `--dbc` and `--field` don't apply to them. `--bits` is DBC notation:
  `START|SIZE@ORDER+`, ORDER 1 Intel or 0 Motorola, `-` for signed, optional `(FACTOR,OFFSET)`. Quote it in the
  shell, `--bits 'B1=15|8@0+'`: unquoted, `|` is a pipe.
- **The same address defined differently in two DBCs** (Mazda's 0x361) is an error until you pick one with a
  bare `--dbc mazda_radar`. A bare name picks among the selected DBCs: where the port selects no radar DBC (upstream
  opendbc's Mazda), add it by bus first, `--dbc 0=mazda_2017 --dbc 0=mazda_radar`.
- **Signals come from the opendbc in use:** the bundled one is upstream openpilot v1.0's, so a fork's extra signals
  are missing until it is pointed at the fork, and a query of one fails listing the signals there are. `stopgo`
  drops the rows it can't fill and names them in the page's notes.
- **To test a DBC change,** override the DBC's role: `--dbc pt=/path/to/branch/mazda_2017.dbc`. The other roles
  still come from carParams. The role names are the port's (pt, radar, ...).
  - With no carParams (a lone short segment), override by bus: `--dbc 0=mazda_2017`.
  - Edited DBCs are re-read; nothing is cached by name.
  - In Python, `dbc=` also takes DBC text, or a dict of messages: `{"MSG": {"address": 0x21D, "signals": {"N":
    "15|8@0+"}}}`, no file needed.
- **--with:**
  - The joined message must be on one src (`@2`), and you must name its signals. A name that clashes needs a
    prefix: `cam=CAM_LANEINFO@2:LINE_VISIBLE` gives the column `cam_LINE_VISIBLE`.
  - Each join adds `<MSG>_age`. Rows with no frame in that segment before them, or one older than `--max-age`,
    get NaN.
  - `NaN == 0` is false, so `--where` drops those rows.
- **`check --where`** summarises only the rows kept. Checksum and counter rates are still those of the frames kept.
- **Warnings:** `warning: DBC mazda_2017: HVAC.NEW_SIGNAL_4 reaches byte 8` is a real DBC bug, but harmless for
  other messages. `rlogscan -q` or `RLOGSCAN_QUIET=1` silences it.
- **Output:** CSV goes to stdout, except check and a CCS compare, which write Markdown. Per-segment errors go to
  stderr and the other segments go on. For a quiet run use `2>/dev/null`, but read stderr on the first run.
- **Message rate:** `check` prints each src's rate in Hz and its longest gap between frames, naming the segment
  where the gap is. Per segment, the gap is in `chk.per_segment["max_gap"]`.
  - Frames carry the time of their CAN batch, so per-frame intervals can be 0. Rates are frames over their span,
    not one over the median interval.

## Recipes

The cruise state against the camera's lane lines, over a whole platform:

```sh
rlogscan -q check ccs:MAZDA_CX5_2022 --root $ROOT --msg CRZ_CTRL --src 0 \
  --with CAM_LANEINFO@2:LINE_VISIBLE,LANE_LINES --max-age 0.6 --where "LINE_VISIBLE == 0"
# CRZ_CTRL's values while the camera sees no lane line
```

Every cruise engagement on a drive, with its start within its segment:

```sh
rlogscan runs logs/00000001--abcdef0123 --msg CRZ_CTRL --src 0 --where "CRZ_ACTIVE == 1"
```

Custom logic over a fleet, testing a PR's DBC (threads, about 15 s for 3000 segments):

```python
from rlogscan.carsegments import CarSegments
from rlogscan.route import Route

cars = CarSegments("MAZDA_CX5_2022", root=ROOT, dbc={"pt": "/pr/opendbc/dbc/mazda_2017.dbc"})  # n=200, seed=0
def fn(seg):
  r = Route([seg.path], seg.dbc)
  epb = r.msg("EPB", src=0).asof(r.msg("ENGINE_DATA", src=0), ["SPEED", "PEDAL_GAS"], max_age=0.5)
  return int(((epb["HOLD_STATE"] == 3) & (epb["SPEED"] > 1)).sum())  # HOLD_STATE: a signal the PR's DBC adds
results, errors = cars.map(fn)   # {segment: result}, {segment: "Error: ..."}; only the downloaded segments
```

- `cars.download()` fetches what's missing. `cars.present()` lists what's there.
- A Table has `tab["col"]`, `tab.names`, `len(tab)`, `tab.where(expr)`, `tab.runs()` and `tab.asof(other, ...)`.
- `tab.meta` records the segments, the DBCs used (name, sha256, why), the platforms and the opendbc commit. Cite
  it in reports.
- Segment names (dongle/route/segment) are public in CCS, so report them. A user's own routes are private: don't
  publish their names.
