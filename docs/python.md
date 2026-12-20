# Python

The examples read the public segment the [command line](cli.md) page downloads, and their outputs are real:

```python
import os
P = os.path.expanduser("~/ccs/segments/ffb6de6f9b0bfadf/0000000a--5aa760d83e/20/rlog.zst")
```

## A route

`Route` takes a route in the device layout (`<route>--<n>/rlog.zst`) or the commaCarSegments one
(`<route>/<n>/rlog.zst`), or a list of rlogs. Each query gives a `Table`: a numpy column per name.

```python
from rlogscan.route import Route

r = Route([P])                                          # or Route("logs/<route>"), Route(..., dbc={"pt": "x.dbc"})
tab = r.msg("CRZ_INFO", src=0)
tab.names
tab["ACCEL_CMD"]
```

```text
['t', 'segment', 'src', 'CTR1', 'ACC_ACTIVE', 'CHKSUM', 'NEW_SIGNAL_7', 'ACC_SET_ALLOWED', 'CRZ_ENDED', 'ACCEL_CMD', 'STATIC_1', 'STATIC_2', 'ERROR_STATUS', '_row']
array([-1021.,  -997.,  -978., ...,   706.,   722.,   736.], shape=(3000,))
```

`checksum_ok` and `counter_ok` are added where the DBC computes a checksum or has a counter for the message.
`r.msg(0x361, dbc="mazda_radar")` reads by address and picks a DBC when two selected ones define it differently, and
`r.event("carState", ["vEgo"])` reads an openpilot event.

Stretches where a condition held, here each stop:

```python
runs = r.msg("ENGINE_DATA", src=0).where("SPEED == 0").runs()
runs["start_in_segment"], runs["duration"], runs["rows"]
```

```text
(array([17.15974833, 47.2196116 ]), array([0.32037953, 9.76969161]), array([ 33, 978]))
```

`where` takes the same expressions as the CLI's `--where` (see [Command line](cli.md#keep-only-some-rows-where)).
`runs` also gives `segment`, `src`, `start` and `end`.

Another message's latest values at each row, and their age:

```python
crz = r.msg("CRZ_CTRL", src=0).asof(r.msg("CAM_LANEINFO", src=2), ["LINE_VISIBLE"], max_age=0.6)
crz["LINE_VISIBLE"], crz["CAM_LANEINFO_age"]
```

```text
(array([nan, nan, nan, ...,  0.,  0.,  0.], shape=(3000,)), array([       nan,        nan,        nan, ..., 0.37086385, 0.38969125,
       0.41030693], shape=(3000,)))
```

NaN where the camera had sent nothing yet, or nothing within `max_age`. Where each column came from:

```python
tab.meta["dbc"]
```

```text
[{'name': 'mazda_2017', 'file': '.../opendbc_repo/opendbc/dbc/mazda_2017.dbc',
  'sha256': '52d591be2ea6363e5d2f5bce95e3f85ceffbffef8936845a4b71da6ad8b408ea', 'why': 'carParams MAZDA_CX5_2022 pt'}]
```

## A whole platform

commaCarSegments, downloaded once into a directory you name (`root=` or `RLOGSCAN_CCS`), any function over each
segment in parallel (8 threads; the reader and zstd release the GIL):

```python
from rlogscan.carsegments import CarSegments

cx5 = CarSegments("MAZDA_CX5_2022", n=3, seed=0)       # all of them without n; several platforms as a list
cx5.download()                                          # {segment: error}; files already there are skipped
results, errors = cx5.map(lambda seg: len(seg.frames.t))
results, errors
```

```text
{}
({'79fa7249f986c2bd/00000011--0975939e0a/9': 313815, 'b36f9b30a01c8521/0000054e--883510d70d/5': 316362,
  'b3268386a696086a/0000011e--be5efa7811/1': 313730}, {})
```

`cx5.check("CRZ_INFO", src=0).markdown()` gives the Markdown of `rlogscan check` (see
[commaCarSegments](ccs.md#query-a-whole-platform)). All 3,000 CX-5 segments take about 15 s.

## One log

```python
from rlogscan.reader import ALL, Log

log = Log(P)
t, addr, src, dat, length = log.can()                   # every CAN frame, dat = the first 8 bytes as a uint64
len(t), addr[:3], src[:3]
```

```text
(316834, array([304, 357, 357], dtype=uint32), array([130,   0, 130], dtype=uint8))
```

Fields of an event, a float64 row per event (or per list element, with `path=[ALL]`), and a Text field:

```python
t, a = log.get("pandaStates", ["voltage", "controlsAllowed"], path=[ALL])
a[:3]
log.text("carParams", "carFingerprint")
```

```text
array([[176.,   1.],
       [275.,   1.],
       [275.,   1.]])
(array([8692.15916564, 8742.1602175 ]), ['MAZDA_CX5_2022', 'MAZDA_CX5_2022'])
```

A nested field is a path: `log.get("carControl", ["torque"], path=["actuators"])`.

A message decoded through a DBC, every frame at once:

```python
from rlogscan.decode import decode, load_dbc

cols = decode(log.can(), load_dbc("mazda_2017"), "ENGINE_DATA", src=0)   # an opendbc name, or a path to a .dbc
list(cols), cols["SPEED"]
```

```text
(['t', 'CHKSUM', 'RPM', 'SPEED', 'PEDAL_GAS'], array([21.35, 21.35, 21.06, ...,  4.64,  4.64,  4.67], shape=(6000,)))
```

## Which DBCs decode which bus

From the log's carParams as the car's port reads them, or overridden:

```python
from rlogscan.dbcs import select

sel = select(log)
{bus: [s.name for s in v] for bus, v in sel.buses.items()}, sel.buses[0][0].why
```

```text
({0: ['mazda_2017'], 2: ['mazda_2017']}, 'carParams MAZDA_CX5_2022 pt')
```

`select(log, dbc={"pt": "findings.dbc"})` replaces one role and keeps the others from carParams;
`select(log, dbc={0: ["mazda_2017"]})` sets a bus outright, without carParams. `sel.for_src(128)` gives an echo's
DBCs: bus 0's.

## Coming from LogReader

rlogscan gives the same values as openpilot's LogReader and opendbc's CANParser (the tests compare them value by
value), as numpy arrays. LogReader turns every message into a Python object and you filter them. rlogscan reads only
the fields you ask for, in C++, and decodes all of a message's frames at once.

An event's field:

```python
# LogReader
from openpilot.tools.lib.logreader import LogReader

lr = list(LogReader(P))
[(m.logMonoTime * 1e-9, m.pandaStates[0].voltage) for m in lr if m.which() == "pandaStates"][:3]

# rlogscan
t, a = Log(P).get("pandaStates", ["voltage"], path=[ALL])
t[:3], a[:3, 0]
```

```text
[(8690.969159912, 176), (8691.068202412, 275), (8691.168491943, 275)]
(array([8690.96915991, 8691.06820241, 8691.16849194]), array([176., 275., 275.]))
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
tab = Route([P]).msg("ENGINE_DATA", src=0)              # the DBC picked from carParams, as the car's port does
tab["t"], tab["SPEED"]
```

| One segment, best of 5 | LogReader | rlogscan | |
|---|---|---|---|
| an event's field (`carState.vEgo`) | 0.161 s | 0.030 s | 5× |
| a CAN signal, through `Route` (DBC selection included) | 0.758 s, with CANParser | 0.044 s | 17× |
| a CAN signal, through `Log.can()` and `decode` | 0.758 s, with CANParser | 0.033 s | 23× |

Timed on segment 1 of openpilot's public demo route, `5beb9b58bd12b691/0000010a--a51155e496`: a full rlog of 60 s,
83,323 events and 424,673 CAN frames, read for `BrakeSysFeatures.Veh_V_ActlBrk`, with identical results. On a
commaCarSegments segment, which logs CAN and little else, the CAN signal is 34 to 46 times faster.

LogReader is still the tool for routes by name from comma connect, and for whole message objects.
