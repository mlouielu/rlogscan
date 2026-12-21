# Command line

`rlogscan <command> --help` lists each command's options. `dump`, `runs` and a route's `compare` write CSV; `check`
and a commaCarSegments `compare` write Markdown.

The examples read one public segment: a CX-5 on its own cruise control, through two stops. Its outputs below are
real, with upstream openpilot master.

```sh
export RLOGSCAN_CCS=~/ccs
rlogscan ccs download ffb6de6f9b0bfadf/0000000a--5aa760d83e/20
R=$RLOGSCAN_CCS/segments/ffb6de6f9b0bfadf/0000000a--5aa760d83e/20/rlog.zst
```

## Name what to read

Every command takes a target:

| Target | Example |
|---|---|
| a route in the device layout, `<route>--<n>/rlog.zst` | `logs/00000001--abcdef0123` |
| a route in the commaCarSegments layout, `<route>/<n>/rlog.zst` | `$RLOGSCAN_CCS/segments/<dongle>/<route>` |
| one rlog | `.../rlog.zst` |
| a commaCarSegments platform, or several | `ccs:MAZDA_CX5_2022`, `ccs:MAZDA_CX5_2022,MAZDA_CX9_2021` |

## Read a CAN message or an openpilot event

A message by name, on bus 0:

```sh
rlogscan dump $R --msg CRZ_INFO --src 0 --field ACCEL_CMD
```

```text
segment,t,src,ACCEL_CMD
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,8690.928341,0,-1021
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,8690.948028,0,-997
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,8690.968944,0,-978
...
```

By address, every signal:

```sh
rlogscan dump $R --msg 0x21b --src 0
```

```text
segment,t,src,CTR1,ACC_ACTIVE,CHKSUM,NEW_SIGNAL_7,ACC_SET_ALLOWED,CRZ_ENDED,ACCEL_CMD,STATIC_1,STATIC_2,ERROR_STATUS
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,8690.928341,0,15,1,169,1,1,0,-1021,2047,0,1
...
```

Any openpilot event; `--path "*"` gives a row per element of a list:

```sh
rlogscan dump $R --event pandaStates --path "*" --field voltage --field controlsAllowed
```

```text
segment,t,voltage,controlsAllowed
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,8690.96916,176,1
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,8691.068202,275,1
...
```

Without `--src`, a message comes from every bus it's on. src 128 + n is a frame openpilot sent on bus n. `--out
file.csv` writes to a file.

## Read frames no DBC defines: `--raw` and `--bits`

A message by address, with no DBC. `--raw` gives each frame's bytes in hex:

```sh
rlogscan dump $R --msg 0x21d --src 2 --raw
```

```text
segment,t,src,length,data
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,8690.928341,2,8,7f3fff10502affff
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,8690.948028,2,8,7f3fff10502affff
...
```

`--bits 'NAME=START|SIZE@ORDER+'` reads an ad hoc signal in DBC notation: ORDER 1 for Intel (little-endian), 0 for
Motorola, `-` for signed, and an optional `(FACTOR,OFFSET)`. Quote it: to the shell, `|` is a pipe. It is decoded as
opendbc decodes a DBC's signals, so it works with `--where`, `--with` and `runs` as any signal does. The camera's
0x21D (undefined in `mazda_2017`) while a car is close ahead:

```sh
rlogscan dump $R --msg 0x21d --src 2 --bits 'B0=7|8@0+' --bits 'B1=15|8@0+' --bits 'B2=23|8@0+' \
  --where "B0 != 127"
```

```text
segment,t,src,B0,B1,B2
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,8705.128495,2,82,18,75
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,8705.149124,2,82,18,75
...
```

All three bytes carry one number, n = 18: byte 0 is 0x40 + n, byte 1 is n, byte 2 is 4n + 3. Only a frame's first 8
bytes are read. To keep a definition, write it into a DBC and pass that with `--dbc`.

## Keep only some rows: `--where`

```sh
rlogscan dump $R --msg ENGINE_DATA --src 0 --where "(SPEED > 5) & (PEDAL_GAS == 0)"
```

```text
segment,t,src,CHKSUM,RPM,SPEED,PEDAL_GAS
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,8690.91946,0,81,964.75,21.35,0
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,8690.91946,0,80,966.75,21.35,0
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,8690.939498,0,107,970.75,21.06,0
...
```

A Python expression over the columns, evaluated by numpy a whole column at a time. It looks like SQL's WHERE, but
isn't:

| SQL | `--where` |
|---|---|
| `SPEED = 0` | `SPEED == 0` |
| `A = 1 AND B > 5` | `(A == 1) & (B > 5)`: `&` `\|` `~`, and each comparison in brackets |
| `X IN (1, 3)` | `np.isin(X, [1, 3])` |
| `X IS NULL` | `np.isnan(X)` |
| `ABS(X) > 2` | `np.abs(X) > 2` |

`t`, `segment` and `src` are columns too. The expression runs as your own Python code, so only use your own.

## Find when something held, and for how long

Each stop: where `SPEED == 0` held, row after row.

```sh
rlogscan runs $R --msg ENGINE_DATA --src 0 --where "SPEED == 0"
```

```text
segment,src,start,end,duration,rows,start_in_segment
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,0,8708.079209,8708.399588,0.320379531,33,17.15974833
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,0,8738.139072,8747.908764,9.769691611,978,47.2196116
```

A 0.3 s stop 17.2 s into the segment, and a 9.8 s one at 47.2 s.

## Join another message's latest values

```sh
rlogscan dump $R --msg CRZ_CTRL --src 0 --field CRZ_ACTIVE --with CAM_LANEINFO@2:LINE_VISIBLE --max-age 0.6 \
  --where "LINE_VISIBLE == 0"
```

```text
segment,t,src,CRZ_ACTIVE,LINE_VISIBLE,CAM_LANEINFO_age
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,8691.428629,0,1,0,0
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,8691.448239,0,1,0,0.019610157
...
```

Each row gets the latest `LINE_VISIBLE` from bus 2 at or before it, and its age. It gets NaN when there was none
within `--max-age`, and `NaN == 0` is false, so `--where` drops those rows. A name that clashes needs a prefix:
`--with cam=CAM_LANEINFO@2:...`.

## Check a message

```sh
rlogscan check $R --msg CRZ_INFO --src 0
```

```text
**CRZ_INFO** on MAZDA_CX5_2022: 1 of 1 segments, 3000 frames (src 0)

checksum ok n/a, counter continuous n/a

rate src 0: 50.0 Hz, longest gap 0.022 s (`ffb6de6f9b0bfadf/0000000a--5aa760d83e/20`)

| signal | min | max | changes in | values |
|---|---|---|---|---|
| CTR1 | 0 | 79 | 100.00 % | 0, 1, 2, 3, 4, 5, 6, 7, ... |
| ACC_ACTIVE | 1 | 1 | 0.00 % | 1 |
| CHKSUM | 0 | 255 | 100.00 % | many |
| NEW_SIGNAL_7 | 1 | 1 | 0.00 % | 1 |
| ACC_SET_ALLOWED | 1 | 1 | 0.00 % | 1 |
| CRZ_ENDED | 0 | 0 | 0.00 % | 0 |
| ACCEL_CMD | -1188 | 1725 | 100.00 % | many |
| STATIC_1 | 2047 | 2047 | 0.00 % | 2047 |
| STATIC_2 | 0 | 0 | 0.00 % | 0 |
| ERROR_STATUS | 1 | 1 | 0.00 % | 1 |

DBC mazda_2017 (52d591be2ea6), opendbc 66b4002800e3, 1 segments
```

"n/a" means the DBC computes no checksum and has no counter for the message. Rates are frames over their span:
frames carry the time of their CAN batch, so the interval between two can be 0. Across a whole platform, see
[commaCarSegments](ccs.md).

## Compare two DBCs, or test a DBC change

The radar's 0x361 through the car's DBC and the radar's, both put on bus 0:

```sh
rlogscan compare $R --msg 0x361 --src 0 --dbc 0=mazda_2017 --dbc 0=mazda_radar --dbc mazda_2017 --dbc mazda_radar
```

```text
segment,t,src,mazda_2017:CTR,mazda_2017:STATIC,mazda_2017:DISTANCE_RELATED,mazda_2017:SPEED_INVERSE,...,mazda_radar:DIST_OBJ,...
ffb6de6f9b0bfadf/0000000a--5aa760d83e/20,8690.979029,0,13,7,1,20.925,...,368,...
...
```

A DBC under test, in place of the car's:

```sh
rlogscan check $R --msg CRZ_INFO --dbc pt=/path/to/branch/mazda_2017.dbc
```

By default each bus is decoded with the DBCs the car's port picks from the log's carParams. `--dbc role=path` (pt,
radar, ...) replaces one of them, and `--dbc bus=name` sets a bus's outright, which a lone segment without carParams
needs. When two selected DBCs define an address differently, name the one to use (`--dbc mazda_radar`). An edited
DBC is re-read: nothing is cached by name.

## Look at it in a browser

```sh
rlogscan plot $R --msg CRZ_CTRL@0:CRZ_ACTIVE --msg ENGINE_DATA@0:SPEED,PEDAL_GAS --out t.html
rlogscan stopgo $R --out stops.html
```

```text
t.html: 3 series in 3 panels, 15000 points
stops.html: 2 stops
```

`plot` draws the signals on one time axis. `stopgo` gives a card per stop: who held the car, who asked to go, and
each step timed. It charts the launch `--after` 25 s past the go, or up to the next stop, with each party's cruise
state as a row, and takes the stops from CAN when the log has no carState.

## Warnings and errors

A DBC whose signals run past their message is warned of once per DBC. `rlogscan -q`, or `RLOGSCAN_QUIET=1` (which
the Python API heeds too), silences it. Errors you can fix are one line; an error in one segment goes to stderr and
the other segments go on.
