# commaCarSegments

[commaCarSegments](https://huggingface.co/datasets/commaai/commaCarSegments) is comma's public dataset of rlogs
by car platform. rlogscan downloads only what you ask for, into the directory `RLOGSCAN_CCS` (or `--root`) names;
there's no default. The "downloaded" counts below are whatever is already in that directory.

## Browse

```sh
export RLOGSCAN_CCS=~/ccs
rlogscan ccs list cx5
```

```text
platform        segments  routes  dongles  downloaded
--------------  --------  ------  -------  ----------
MAZDA_CX5              4       3        1           1
MAZDA_CX5_2022     3,096   1,609       85          89
```

What a platform holds. `--size` asks Hugging Face for the file sizes, without downloading them:

```sh
rlogscan ccs show MAZDA_CX9_2021 --size
```

```text
MAZDA_CX9_2021
  index          567 segments, 246 routes, 14 dongles
  downloaded     14 segments, 19.2 MB
  logged         14 min 0 s, 92,417 events, 4,419,995 CAN frames
  download size  781.0 MB, 761.8 MB of it not yet here
```

A platform, dongle, route or segment works; `--routes` adds a row per route, `--markdown` gives a table to paste:

```sh
rlogscan ccs show ffb6de6f9b0bfadf --routes
```

```text
ffb6de6f9b0bfadf (MAZDA_CX5_2022)
  index       50 segments, 2 routes, 1 dongle
  downloaded  2 segments, 3.0 MB
  logged      2 min 0 s, 13,203 events, 633,460 CAN frames

route                                  platform        segments  downloaded  seconds  events  CAN frames
-------------------------------------  --------------  --------  ----------  -------  ------  ----------
ffb6de6f9b0bfadf/0000000a--5aa760d83e  MAZDA_CX5_2022        45           2    120.0  13,203     633,460
ffb6de6f9b0bfadf/0000000b--e85734133a  MAZDA_CX5_2022         5           0        -       -           -
```

Segment names, one per line (`--present` or `--missing`; `--path` for local paths):

```sh
rlogscan ccs segments ffb6de6f9b0bfadf/0000000a--5aa760d83e --missing
```

```text
ffb6de6f9b0bfadf/0000000a--5aa760d83e/0
ffb6de6f9b0bfadf/0000000a--5aa760d83e/3
...
```

The index is checked once a day (`--refresh` checks now). Sizes and each log's stats are cached under the root.

## Download

```sh
rlogscan ccs download MAZDA_CX9_2021 --n 20 --seed 0   # 20 picked at random, the same 20 for the same seed
```

Only what isn't there yet is fetched; rerun to retry failures. An existing read-only copy of the dataset works
through a writable root that links to it (the index, `database.json`, is written to the root):

```sh
mkdir root && ln -s /copy/segments root/segments
```

## Query a whole platform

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
...
```

Without `--n`, every segment: all 3,000 CX-5 segments take about 15 s once downloaded. `--no-download` reads only
the segments already there, and `--segment <dongle/route/seg>` names some. Several platforms are one target:
`ccs:MAZDA_CX5_2022,MAZDA_CX9_2021`. `compare` works over a platform too, as Markdown with a section per DBC.

From Python, with any function over each segment: see [Python](python.md#a-whole-platform).
