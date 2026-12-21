# rlogscan

Read openpilot rlogs fast and at scale: CAN decoded through the car's own DBCs, any openpilot message by name, over
your routes or thousands of [commaCarSegments](https://huggingface.co/datasets/commaai/commaCarSegments) at once,
from the command line or Python.

**Docs:** [mlouielu.github.io/rlogscan](https://mlouielu.github.io/rlogscan/)

## Quick start

```sh
pip install rlogscan
```

Each command downloads one public commaCarSegments segment of a car (`--n 1 --seed 0`, the same one every time)
into `~/ccs` and reads a CAN message: through the car's own DBC, or as bits you define. `dump` prints its rows as
CSV.

Two signals, a Toyota RAV4's steering angle and the driver's torque on the wheel:

```
rlogscan dump ccs:TOYOTA_RAV4_TSS2 --msg STEER_TORQUE_SENSOR --src 0 \
  --field STEER_ANGLE --field STEER_TORQUE_DRIVER \
  --n 1 --seed 0 --root ~/ccs | head -4

segment,t,src,STEER_ANGLE,STEER_TORQUE_DRIVER
8e86b95c9ef75e95/00000098--68af7f1934/15,927.6970597,0,-2.292,14
8e86b95c9ef75e95/00000098--68af7f1934/15,927.7172822,0,-2.292,14
8e86b95c9ef75e95/00000098--68af7f1934/15,927.7373753,0,-2.292,16
```

Bits of your own, no DBC needed: a Tesla Model 3's speed message, 0x257, read with `--bits` in DBC notation (start bit
12, 12 bits, Intel, scaled by 0.08 and offset by -40; then a 4-bit counter). It reads what the DBC's `DI_vehicleSpeed`
and `DI_speedCounter` do:

```
rlogscan dump ccs:TESLA_MODEL_3 --msg 0x257 --src 0 \
  --bits 'SPEED=12|12@1+ (0.08,-40)' --bits 'COUNTER=8|4@1+' \
  --n 1 --seed 0 --root ~/ccs | head -4

segment,t,src,SPEED,COUNTER
56ea5385020f367a/000000a5--647c7d2e45/12,31748.51306,0,41.52,13
56ea5385020f367a/000000a5--647c7d2e45/12,31748.52293,0,41.52,14
56ea5385020f367a/000000a5--647c7d2e45/12,31748.55203,0,41.52,15
```

Every signal, summarised by `check`: a Mazda CX-5's four wheel speeds, with the message's rate, gaps, checksums,
counters and each signal's range:

```
rlogscan check ccs:MAZDA_CX5_2022 --msg WHEEL_SPEEDS --src 0 \
  --n 1 --seed 0 --root ~/ccs

**WHEEL_SPEEDS** on MAZDA_CX5_2022: 1 of 1 segments, 6000 frames (src 0)

checksum ok n/a, counter continuous n/a

rate src 0: 100.0 Hz, longest gap 0.021 s (`79fa7249f986c2bd/00000011--0975939e0a/9`)

| signal | min | max | changes in | values |
|---|---|---|---|---|
| FL | 113.02 | 117.45 | 100.00 % | many |
| FR | 113.24 | 117.64 | 100.00 % | many |
| RL | 113.2 | 117.55 | 100.00 % | many |
| RR | 113.02 | 118.59 | 100.00 % | many |

DBC mazda_2017 (52d591be2ea6), opendbc 66b4002800e3, 1 segments
```

## commaCarSegments

[commaCarSegments](https://huggingface.co/datasets/commaai/commaCarSegments) is comma's public dataset of openpilot
logs by car: 188,883 one-minute segments of 188 platforms from 28 brands, recorded by 5,146 devices. A Toyota RAV4
alone has 11,575 segments. Each segment's rlog holds the car's CAN on every bus, so it is where to check what a
message does, how healthy its checksums and counters are, or what a DBC change reads, across many cars of one model.

rlogscan reads its index from Hugging Face, checked once a day, and downloads only what you ask for, into the folder
`--root` (or `RLOGSCAN_CCS`) names; there is no default. What a platform holds, and how much of it you have:

```
rlogscan ccs list cx5 --root ~/ccs

platform        segments  routes  dongles  downloaded
--------------  --------  ------  -------  ----------
MAZDA_CX5              4       3        1           0
MAZDA_CX5_2022     3,096   1,609       85           1
```

`--size` asks Hugging Face for the file sizes, downloading nothing:

```
rlogscan ccs show MAZDA_CX5_2022 --size --root ~/ccs

MAZDA_CX5_2022
  index          3,096 segments, 1,609 routes, 85 dongles
  downloaded     1 segment, 1.4 MB
  logged         1 min 0 s, 6,600 events, 313,815 CAN frames
  download size  4.19 GB, 4.19 GB of it not yet here
```

A `ccs:PLATFORM` target, as in the quick start, works with every command: `--n 200 --seed 0` samples segments, the
missing ones are downloaded first, and the segments are read in parallel. `rlogscan ccs download` fetches a sample
ahead, and `CarSegments("MAZDA_CX5_2022").map(fn)` runs any Python over each segment. Segment names
(`dongle/route/segment`) are public, so results can cite them. More in
[commaCarSegments](https://mlouielu.github.io/rlogscan/ccs.html).

## Install

From PyPI, for Linux (x86_64, aarch64) and macOS (arm64), with Python 3.12 or newer. The wheel bundles what rlogscan
needs from openpilot v1.0: a prebuilt reader, compiled against its cereal, and its opendbc, for the DBCs and car
ports. Nothing is compiled, and no openpilot checkout is needed.

```sh
pip install rlogscan

# the reader and the opendbc in use
rlogscan info
```

To read with a fork's or a newer openpilot, point rlogscan at its checkout: `OPENPILOT_ROOT=~/openpilot`, or
`rlogscan.set_openpilot("~/openpilot")` from Python. Its opendbc is then used instead, and `rlogscan build` (about 5 s,
with git, a C++17 compiler) rebuilds the reader against its cereal, for the fields it adds.

From a clone, inside an openpilot checkout, where it finds it:

```sh
git clone --depth 1 https://github.com/commaai/openpilot.git
git -C openpilot submodule update --init --depth 1 opendbc_repo
git clone https://github.com/mlouielu/rlogscan openpilot/rlogscan
cd openpilot/rlogscan

# the venv, cereal's C++ if openpilot hasn't been built, then the reader
uv run rlogscan build
```

See [Install](https://mlouielu.github.io/rlogscan/install.html).

## When to rebuild

The prebuilt reader reads logs of any openpilot version. Rebuild it (`rlogscan build`) only to read fields that a
newer or forked cereal adds; `rlogscan info` says when the checkout's cereal differs.

A reader built from a checkout is tied to it: rerun `rlogscan build` when its cereal schema changes, or rlogscan's
reader in `rlogscan/csrc/` does. Every command then warns `... changed since the reader was built: run rlogscan
build`, and `rlogscan info` says what is out of date and exits 1. DBC changes need no rebuild.

## How-to

**Check a message across a whole platform:** rate, gaps, checksums and each signal's values, over every segment at
once. Without `--n`, all 3,096 CX-5 segments take about 15 s once downloaded.

```sh
rlogscan check ccs:MAZDA_CX5_2022 --msg CRZ_INFO --src 0 \
  --n 3 --seed 0 --root ~/ccs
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
# a public CX-5 segment with two stops, into ~/ccs
rlogscan ccs download ffb6de6f9b0bfadf/0000000a--5aa760d83e/20 --root ~/ccs

# each stop: where SPEED == 0 held, row after row
rlogscan runs ~/ccs/segments/ffb6de6f9b0bfadf/0000000a--5aa760d83e/20/rlog.zst \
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

The 100 segments, of 93 routes, are 135 MB of rlog.zst: 659,861 events and 31,432,048 CAN frames. `ENGINE_DATA` has
599,674 of those frames, and the three messages 1,199,385.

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
uv run bench/vs_logreader.py rlog.zst \
  --event carState --fields vEgo,aEgo \
  --msg BrakeSysFeatures --signal Veh_V_ActlBrk \
  --msgs BrakeSysFeatures,EngVehicleSpThrottle2
```

## License

[BSD-3-Clause-Clear](https://github.com/mlouielu/rlogscan/blob/main/LICENSE). The wheels bundle
[opendbc](https://github.com/commaai/opendbc) (MIT, comma.ai), with its license.
