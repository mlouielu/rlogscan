# rlogscan

Read openpilot rlogs fast and at scale: CAN decoded through the car's own DBCs, any openpilot message by name, over
your routes or thousands of [commaCarSegments](https://huggingface.co/datasets/commaai/commaCarSegments) at once,
from the command line or Python.

**Docs:** [docs/](docs/index.md)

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

```sh
# the venv, cereal's C++ if openpilot hasn't been built, then the reader
uv run rlogscan build

# the openpilot checkout, and whether the reader is up to date with it
uv run rlogscan info
```

rlogscan looks for openpilot in the directories above it; anywhere else, set `OPENPILOT_ROOT`. `uv run rlogscan`
runs the CLI, or activate `.venv` to run `rlogscan` directly. See [Install](docs/install.md).

## When to rebuild

Rerun `uv run rlogscan build` when openpilot's cereal schema changes, or rlogscan's reader in `csrc/` does. Every
command then warns `... changed since the reader was built: run rlogscan build`, and `rlogscan info` says what is out
of date and exits 1. DBC changes need no rebuild.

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

More in the [command line](docs/cli.md), [commaCarSegments](docs/ccs.md) and [Python](docs/python.md) docs.

### LogReader and rlogscan

The same two reads from one rlog, an event's field and a CAN signal:

<table>
<tr><th>LogReader</th><th>rlogscan</th></tr>
<tr>
<td>

```python
import math
from openpilot.tools.lib.logreader import LogReader
from opendbc.can.parser import CANParser

lr = list(LogReader("rlog.zst"))

# an event's field
v_ego = [(m.logMonoTime * 1e-9, m.carState.vEgo)
         for m in lr if m.which() == "carState"]

# a CAN signal, through the DBC you name
frames = [(m.logMonoTime,
           [(c.address, c.dat, c.src) for c in m.can])
          for m in lr if m.which() == "can"]
cp = CANParser("mazda_2017", [("ENGINE_DATA", math.nan)], 0)
cp.update(frames)
speed = cp.vl_all["ENGINE_DATA"]["SPEED"]
```

</td>
<td>

```python
from rlogscan.reader import Log
from rlogscan.route import Route

# an event's field
t, a = Log("rlog.zst").get("carState", ["vEgo"])

# a CAN signal, through the DBC the car's port picks
tab = Route(["rlog.zst"]).msg("ENGINE_DATA", src=0)
t, speed = tab["t"], tab["SPEED"]
```

</td>
</tr>
</table>

| One segment, best of 5 | LogReader | rlogscan | |
|---|---|---|---|
| an event's field (`carState.vEgo`) | 0.161 s | 0.030 s | 5× |
| a CAN signal, through `Route` | 0.758 s, with CANParser | 0.044 s | 17× |
| a CAN signal, through `Log.can()` and `decode` | 0.758 s, with CANParser | 0.033 s | 23× |

Timed on segment 1 of openpilot's public demo route, `5beb9b58bd12b691/0000010a--a51155e496`: a full rlog of 60 s,
83,323 events and 424,673 CAN frames, read for `BrakeSysFeatures.Veh_V_ActlBrk`. Both sides give the same values,
and the tests compare them. LogReader is still the tool for routes by name from comma connect, and for whole message
objects. See [Coming from LogReader](docs/python.md#coming-from-logreader).

## License

[BSD-3-Clause-Clear](LICENSE).
