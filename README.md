# rlogscan

Read openpilot rlogs fast and at scale: CAN decoded through the car's own DBCs, any openpilot message by name, over
your routes or thousands of [commaCarSegments](https://huggingface.co/datasets/commaai/commaCarSegments) at once,
from the command line or Python.

**Docs:** [mlouielu.github.io/rlogscan](https://mlouielu.github.io/rlogscan/)

## Quick start

```sh
# openpilot, with its opendbc: rlogscan reads with its cereal and DBCs
git clone --depth 1 https://github.com/commaai/openpilot.git
git -C openpilot submodule update --init --depth 1 opendbc_repo

# rlogscan inside it, where it finds openpilot
git clone https://github.com/mlouielu/rlogscan openpilot/rlogscan
cd openpilot/rlogscan

# build the reader
uv run rlogscan build

# one public CX-5 segment, into ~/ccs
uv run rlogscan ccs download MAZDA_CX5_2022 --n 1 --root ~/ccs

# its rate, gaps and each signal's values
uv run rlogscan check ccs:MAZDA_CX5_2022 --msg CRZ_CTRL --src 0 --no-download --root ~/ccs
```

Have an openpilot checkout already, a fork or a built one? Clone rlogscan into it instead.

## Prerequisites

- Linux, git, a C++17 compiler, Python 3.12+ and [uv](https://docs.astral.sh/uv/)
- An [openpilot](https://github.com/commaai/openpilot) checkout with its `opendbc_repo` submodule: rlogscan reads
  with its cereal schema, DBCs and car ports, so a fork works too

## Build and install

From PyPI, for Linux (x86_64, aarch64) and macOS (arm64). The wheel includes a prebuilt reader, compiled against
openpilot v1.0, so nothing is compiled on install. An openpilot checkout is still needed, for its opendbc:

```sh
pip install rlogscan

# where the openpilot checkout is
export OPENPILOT_ROOT=~/openpilot

# the reader, the checkout, and whether they match
rlogscan info
```

From a clone, as in the quick start:

```sh
# the venv, cereal's C++ if openpilot hasn't been built, then the reader
uv run rlogscan build

# the openpilot checkout, and whether the reader is up to date with it
uv run rlogscan info
```

A clone finds openpilot in the directories above it; anywhere else, set `OPENPILOT_ROOT`. See
[Install](https://mlouielu.github.io/rlogscan/install.html).

## When to rebuild

The prebuilt reader from PyPI reads logs of any openpilot version. Rebuild it (`rlogscan build`) only to read fields
that a newer or forked cereal adds; `rlogscan info` says when the checkout's cereal differs.

A reader built from a clone: rerun `uv run rlogscan build` when openpilot's cereal schema changes, or rlogscan's
reader in `rlogscan/csrc/` does. Every command then warns `... changed since the reader was built: run rlogscan
build`, and `rlogscan info` says what is out of date and exits 1. DBC changes need no rebuild.

## How-to

**Check a message across a whole platform:** rate, gaps, checksums and each signal's values, over every segment at
once. Without `--n`, all 3,096 CX-5 segments take about 15 s once downloaded.

```sh
rlogscan check ccs:MAZDA_CX5_2022 --msg CRZ_INFO --src 0 --n 3 --seed 0
```

```text
**CRZ_INFO** on MAZDA_CX5_2022: 3 of 3 segments, 9000 frames (src 0)

checksum ok n/a, counter continuous n/a

rate src 0: 50.0 Hz, longest gap 0.031 s (`b36f9b30a01c8521/0000054e--883510d70d/5`)

| signal | min | max | changes in | values |
|---|---|---|---|---|
| CTR1 | 0 | 15 | 100.00 % | 0, 1, 2, 3, 4, 5, 6, 7, ... |
| ACC_ACTIVE | 0 | 1 | 0.00 % | 0, 1 |
| CHKSUM | 0 | 255 | 100.00 % | many |
| NEW_SIGNAL_7 | 1 | 1 | 0.00 % | 1 |
| ACC_SET_ALLOWED | 0 | 1 | 66.67 % | 0, 1 |
...
```

**Find every stretch where something held:** each stop of a drive, from where `SPEED == 0` held row after row.

```sh
# a public CX-5 segment with two stops
rlogscan ccs download ffb6de6f9b0bfadf/0000000a--5aa760d83e/20

# each stop: where SPEED == 0 held, row after row
rlogscan runs $RLOGSCAN_CCS/segments/ffb6de6f9b0bfadf/0000000a--5aa760d83e/20/rlog.zst \
  --msg ENGINE_DATA --src 0 --where "SPEED == 0"
```

```text
segment,src,start,end,duration,rows,start_in_segment
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,0,8708.079209,8708.399588,0.320379531,33,17.15974833
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,0,8738.139072,8747.908764,9.769691611,978,47.2196116
```

More in the docs:
[command line](https://mlouielu.github.io/rlogscan/cli.html),
[commaCarSegments](https://mlouielu.github.io/rlogscan/ccs.html),
[Python](https://mlouielu.github.io/rlogscan/python.html).

### LogReader and rlogscan

The same reads from one rlog: an event's fields, and signals of two CAN messages.

<table>
<tr><th>LogReader</th><th>rlogscan</th></tr>
<tr>
<td>

```python
import math
from openpilot.tools.lib.logreader import LogReader
from opendbc.can.parser import CANParser

lr = list(LogReader("rlog.zst"))

# an event's fields
cs = [(m.logMonoTime * 1e-9, m.carState.vEgo,
       m.carState.aEgo, m.carState.steeringAngleDeg)
      for m in lr if m.which() == "carState"]

# CAN signals, through the DBC you name
frames = [(m.logMonoTime,
           [(c.address, c.dat, c.src) for c in m.can])
          for m in lr if m.which() == "can"]
cp = CANParser("mazda_2017", [("ENGINE_DATA", math.nan),
                              ("CRZ_INFO", math.nan)], 0)
cp.update(frames)
speed = cp.vl_all["ENGINE_DATA"]["SPEED"]
accel = cp.vl_all["CRZ_INFO"]["ACCEL_CMD"]
```

</td>
<td>

```python
from rlogscan.reader import Log
from rlogscan.route import Route

# an event's fields
t, a = Log("rlog.zst").get(
  "carState", ["vEgo", "aEgo", "steeringAngleDeg"])

# CAN signals, through the DBC the car's port picks;
# the route reads the frames once
r = Route(["rlog.zst"])
speed = r.msg("ENGINE_DATA", src=0)["SPEED"]
accel = r.msg("CRZ_INFO", src=0)["ACCEL_CMD"]
```

</td>
</tr>
</table>

Both give the same values, and the tests compare them; rlogscan is 12 to 57 times faster on CAN (see
[Benchmark](#benchmark)). LogReader is still the tool for routes by name from comma connect, and for whole message
objects. See [Coming from LogReader](https://mlouielu.github.io/rlogscan/python.html#coming-from-logreader).

## Benchmark

`bench/vs_logreader.py` reads each segment both ways, LogReader (with opendbc's CANParser for CAN) and rlogscan,
checks that every value agrees, and times them:

```sh
# 100 CX-5 segments from commaCarSegments, sampled with seed 0
uv run bench/vs_logreader.py ccs:MAZDA_CX5_2022 --root ~/ccs
```

| 100 segments of 93 routes, 135 MB | LogReader | rlogscan | faster |
|---|---|---|---|
| an event's fields: `pandaStates` voltage, current | 2.00 s | 1.10 s | 1.8× |
| every CAN frame | 54.63 s | 0.96 s | 57× |
| a CAN signal: `ENGINE_DATA.SPEED` | 49.71 s | 1.15 s | 43× |
| every signal of 3 messages: `ENGINE_DATA`, `CRZ_INFO`, `CRZ_CTRL` | 58.44 s | 1.22 s | 48× |
| a CAN signal, both on 8 threads | 55.68 s | 0.36 s | 153× |

Values agree on all 100 segments.

Each task reads each segment from its file, one after another. The last row runs both on the same 8 threads:
LogReader gains nothing, since its decoding holds the GIL, while rlogscan's reader and zstd release it and run in
parallel. A commaCarSegments log is mostly CAN. A drive's full
rlog has every service: on segment 1 of openpilot's public demo route (`5beb9b58bd12b691/0000010a--a51155e496`,
83,323 events), three `carState` fields are 6.7 times faster, every CAN frame 21 times, a CAN signal 12 times and
every signal of 3 messages 14 times.

```sh
# any rlogs, with an event and a CAN signal of their car
uv run bench/vs_logreader.py rlog.zst --event carState --fields vEgo,aEgo --msg BrakeSysFeatures \
  --signal Veh_V_ActlBrk --msgs BrakeSysFeatures,EngVehicleSpThrottle2
```

## License

[BSD-3-Clause-Clear](https://github.com/mlouielu/rlogscan/blob/main/LICENSE).
