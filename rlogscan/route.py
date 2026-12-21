"""Routes: CAN messages decoded through each segment's DBC selection, and any openpilot event, as Tables.

  r = Route("logs/00000001--abcdef0123")                          # its segments, <dir>/<route>--<n>/rlog.zst
  r = Route("<ccs root>/segments/<dongle>/<route>")               # or <route dir>/<n>/rlog.zst, the CCS layout
  r = Route([path, ...])                                          # or these rlogs, in this order
  r = Route(..., dbc={"pt": "findings.dbc"})                      # DBC overrides, as dbcs.select
  r.msg("CRZ_INFO", src=0)       # t, segment, src, a column per signal, checksum_ok / counter_ok, _row
  r.msg(0x21B, dbc="mazda_radar")                                 # by address; dbc= picks a selected DBC by name
  r.event("carState", ["vEgo", "aEgo"])                           # t, segment, a column per field, _row
  r.msg("CRZ_INFO").where("STOPPING == 1").runs()

A message's rows come from every src (or the one asked for, openpilot's sent and rejected echoes included) whose
DBCs define it, segment by segment, src by src, in time order. Two DBCs defining it differently (by name or address,
as mazda_2017's RADAR_DISTANCE and mazda_radar's RADAR_TRACK_361 are both 0x361) is an error unless dbc= names one.
Identical definitions decode each frame once, from the first DBC (meta["also_defined_in"] names the others), and a
definition without signals, a placeholder (mazda_radar's CRZ_INFO), gives way to one with them. Counters are checked
within a segment, never across.

Each segment's CAN frames and DBC selection are kept after the first read (all segments' at once, in threads, by
r.load() or the first msg); decoded signals never are, so a DBC
edit is never served stale. meta records the segments, their start times, the message, the DBCs used (name, file,
sha256, why), the platforms and flags, the opendbc commit and the reader's cereal hash.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np

from rlogscan.dbcs import Selection, Source, car_params, select
from rlogscan.decode import bits_dbc, decode, find_message, parse_dbc, raw
from rlogscan.reader import BUILT_CEREAL_HASH, Frames, Log
from rlogscan.table import Table

WORKERS = 8  # threads loading a route's segments


def segment_name(path: Path) -> str:
  """dongle/route/segment in the CCS layout, else the segment directory's name (<route>--<n>)"""
  seg = path.parent
  if seg.name.isdigit():
    return f"{seg.parent.parent.name}/{seg.parent.name}/{seg.name}"
  return seg.name


def segment_key(name: str) -> tuple[str, int]:
  """a segment name's place in order: by route, then by segment number (2 before 11), in either layout"""
  for sep in ("/", "--"):
    route, _, n = name.rpartition(sep)
    if route and n.isdigit():
      return route, int(n)
  return name, -1


def find_segments(where) -> list[Path]:
  """the rlogs of a target, in segment order: a list of paths as given, one rlog, a route in the CCS layout
  (<route>/<n>/rlog.zst) or in the device's (<route>--<n>/rlog.zst). FileNotFoundError when none are there"""
  if isinstance(where, (list, tuple)):
    return [Path(p) for p in where]
  p = Path(where)
  if p.is_file():
    return [p]
  if p.is_dir() and (numbered := [d for d in p.iterdir() if d.name.isdigit() and (d / "rlog.zst").is_file()]):
    return [d / "rlog.zst" for d in sorted(numbered, key=lambda d: int(d.name))]
  dirs = [d for d in p.parent.glob(f"{p.name}--*")
          if d.name.rsplit("--", 1)[1].isdigit() and (d / "rlog.zst").is_file()]
  if dirs:
    return [d / "rlog.zst" for d in sorted(dirs, key=lambda d: int(d.name.rsplit("--", 1)[1]))]
  raise FileNotFoundError(f"no segments for {where}: neither <route>--<n>/rlog.zst nor <route>/<n>/rlog.zst")


_UNREAD = object()


class Segment:
  """one rlog: its CAN frames, DBC selection (dbc overrides as dbcs.select) and start time, read once and kept"""

  def __init__(self, path, dbc=None, route=None):
    self.path = Path(path)
    self.name = segment_name(self.path)
    self.dbc = dbc
    self.route = route  # the Route it is part of, whose other segments lend it carParams if it has none
    self._loaded = None
    self._car = _UNREAD

  def log(self) -> Log:
    """the segment's rlog, opened (and decompressed) anew"""
    return Log(self.path)

  def car_params(self):
    """dbcs.car_params of this segment's log, read once"""
    if self._car is _UNREAD:
      self._car = car_params(self.log())
    return self._car

  def load(self, log: Log | None = None):
    """read the frames, the DBC selection and the start now, from log when it is already open"""
    self._load(log)

  def _load(self, log: Log | None = None) -> tuple[Frames, Selection, float]:
    if self._loaded is None:
      log = log or self.log()
      self._car = car_params(log)
      fallback = (lambda: self.route.lend_car_params(self)) if self.route is not None else None
      self._loaded = (log.can(), select(log, self.dbc, fallback), log.span()[0])
    return self._loaded

  @property
  def frames(self) -> Frames:
    """every CAN frame of the segment, as Log.can gives them"""
    return self._load()[0]

  @property
  def selection(self) -> Selection:
    """which DBCs decode which bus, as dbcs.select gives it"""
    return self._load()[1]

  @property
  def start(self) -> float:
    """the time of the segment's first event, in seconds of logMonoTime"""
    return self._load()[2]


def _label(message: str | int) -> str:
  """a message as asked for: its name, or its address in hex"""
  return hex(message) if isinstance(message, int) else repr(message)


def _stack(parts) -> dict[str, np.ndarray]:
  """(segment, src, columns) parts as one table's columns: t, segment, src, the rest, and _row"""
  names = list(parts[0][2])
  cols: dict[str, list] = {k: [] for k in ["t", "segment", "src", *names[1:]]}
  for i, s, c in parts:
    n = len(c["t"])
    cols["segment"].append(np.full(n, i))
    cols["src"].append(np.full(n, s, np.uint8))
    for k in names:
      cols[k].append(c[k])
  out = {k: np.concatenate(v) for k, v in cols.items()}
  out["_row"] = np.arange(len(out["t"]))
  return out


def _definition(m) -> tuple:
  """what decoding a message depends on: its address, size, and every signal's layout"""
  return m.address, m.size, tuple(sorted((s.name, s.start_bit, s.size, s.is_little_endian, s.is_signed, s.factor,
                                          s.offset) for s in m.sigs.values()))


def _load_source(source: Source):
  """the source's DBC as it is now, and the source with the hash of the text parsed: a DBC edited since the
  segment's selection is decoded, and recorded, as edited"""
  dbc, sha256 = parse_dbc(source.name if source.file.startswith("generated:") else source.file)
  return dbc, replace(source, sha256=sha256)


class Route:
  """a route's segments, as find_segments finds them from where, queried as Tables: msg for a CAN message, event
  for an openpilot event. dbc overrides the DBCs the car's port selects, as dbcs.select takes them"""

  def __init__(self, where, dbc=None):
    self.where = where
    self.segments = [Segment(p, dbc, self) for p in find_segments(where)]

  def lend_car_params(self, seg: Segment):
    """the carParams of the segment nearest seg that has them (the earlier on a tie), and its name: a route is one
    car, and its last segment may end before its first carParams"""
    i = self.segments.index(seg)
    for other in sorted(self.segments, key=lambda s: (abs(self.segments.index(s) - i), self.segments.index(s))):
      if other is not seg and (car := other.car_params()) is not None:
        return car, other.name
    return None

  def __len__(self) -> int:
    return len(self.segments)

  def load(self, workers=WORKERS):
    """every segment's frames read now, in threads (the reader and zstd release the GIL)"""
    todo = [s for s in self.segments if s._loaded is None]
    if len(todo) > 1:
      with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(lambda s: s.load(), todo))

  def _meta(self, **extra) -> dict:
    return {"route": str(self.where), "segments": [s.name for s in self.segments], "cereal": BUILT_CEREAL_HASH,
            **extra}

  def msg(self, message: str | int, src: int | None = None, dbc: str | None = None) -> Table:
    """a CAN message's rows over the route, by name or address: t, segment, src, a column per signal, checksum_ok and
    counter_ok where the DBC has them, and _row. Only src's frames when given; dbc names one of the selected DBCs when
    several define the message differently. KeyError when no selected DBC defines it"""
    self.load()
    found = []  # (segment, src, source, dbc, message) for every selected DBC that defines the message
    for i, seg in enumerate(self.segments):
      srcs = [src] if src is not None else np.unique(seg.frames.src).tolist()
      for s in srcs:
        for source in seg.selection.for_src(s):
          if dbc is not None and dbc not in (source.name, Path(source.name).stem):
            continue
          d, source = _load_source(source)
          try:
            found.append((i, s, source, d, find_message(d, message)))
          except KeyError:
            continue
    if not found:
      raise KeyError(f"no selected DBC defines {_label(message)}" + (f" on src {src}" if src is not None else "")
                     + (f" in {dbc}" if dbc else ""))
    # a definition without signals (a placeholder, as mazda_radar's CRZ_INFO) doesn't count next to a real one
    if any(m.sigs for *_, m in found):
      found = [f for f in found if f[4].sigs]
    if len({_definition(m) for *_, m in found}) > 1:
      defs = ", ".join(sorted({f"{m.name} in {source.name}" for _, _, source, _, m in found}))
      raise ValueError(f"{_label(message)} is defined differently by several DBCs ({defs}): pick one with dbc=")
    # identical definitions in several DBCs on one src: each frame decoded once, from the first
    first: dict[tuple[int, int], Source] = {}
    for i, s, source, _, _ in found:
      first.setdefault((i, s), source)
    also = sorted({source.name for i, s, source, _, _ in found if first[(i, s)] != source})
    parts = [(i, s, source, m.name, decode(self.segments[i].frames, d, m.name, s))
             for i, s, source, d, m in found if first[(i, s)] == source]

    out = _stack([(i, s, c) for i, s, _, _, c in parts])
    used = {asdict(source)["sha256"]: asdict(source) for _, _, source, _, _ in parts}
    sels = [seg.selection for seg in self.segments]
    meta = self._meta(message=parts[0][3], dbc=list(used.values()), also_defined_in=also,
                      segment_starts=[seg.start for seg in self.segments],
                      platforms=sorted({x.platform for x in sels if x.platform}),
                      flags=sorted({x.flags for x in sels if x.flags is not None}),
                      opendbc_commit=sels[0].opendbc_commit)
    return Table(out, meta)

  def raw(self, address: int, src: int | None = None) -> Table:
    """every frame at the address over the route as it is, with no DBC: t, segment, src, length, data (its bytes in
    hex, the first 8), and _row. Only src's frames when given"""
    return self._undecoded(address, src, lambda frames, s: raw(frames, address, s))

  def bits(self, address: int, specs: dict[str, str], src: int | None = None) -> Table:
    """ad hoc signals at the address over the route, with no DBC: specs is {name: "START|SIZE@ORDER+"} in DBC notation,
    with an optional "(FACTOR,OFFSET)", decoded as opendbc decodes a DBC's signals (decode.bits_dbc). t, segment, src,
    a column per signal, and _row"""
    dbc = bits_dbc(address, specs)
    return self._undecoded(address, src, lambda frames, s: decode(frames, dbc, address, s))

  def _undecoded(self, address: int, src: int | None, read) -> Table:
    """read(frames, src) of every segment's frames at the address, on src or on every src it is on, as a Table"""
    if not isinstance(address, int):
      raise TypeError(f"raw frames and ad hoc bits are by address, not a name: give 0x... for {address!r}")
    self.load()
    parts = []
    for i, seg in enumerate(self.segments):
      f = seg.frames
      srcs = [src] if src is not None else np.unique(f.src[f.address == address]).tolist()
      parts += [(i, s, read(f, s)) for s in srcs]
    if not parts:
      raise KeyError(f"no frames at {_label(address)}" + (f" on src {src}" if src is not None else ""))
    meta = self._meta(message=_label(address), dbc=[], segment_starts=[seg.start for seg in self.segments])
    return Table(_stack(parts), meta)

  def event(self, event: str, fields, path=(), rows_per_event=1) -> Table:
    """an openpilot event's fields over the route: t, segment, a column per field, and _row. fields and path as
    Log.get takes them"""
    names = [f if isinstance(f, str) else f"{f[0]}[{f[1]}]" for f in fields]
    ts, segs, vals, starts = [], [], [], []
    for i, seg in enumerate(self.segments):
      log = seg.log()
      t, a = log.get(event, fields, path=path, rows_per_event=rows_per_event)
      ts.append(t)
      segs.append(np.full(len(t), i))
      vals.append(a)
      starts.append(seg._loaded[2] if seg._loaded else log.span()[0])
    a = np.concatenate(vals) if vals else np.empty((0, len(names)))
    out = {"t": np.concatenate(ts), "segment": np.concatenate(segs)} | {k: a[:, j] for j, k in enumerate(names)}
    out["_row"] = np.arange(len(out["t"]))
    return Table(out, self._meta(event=event, path=list(path), segment_starts=starts))
