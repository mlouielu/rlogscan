"""Results: named numpy columns of one length, and where they came from.

  tab["t"], tab["STOPPING"], len(tab), tab.names
  tab.where("STOPPING == 1")                       # the rows where an expression of the columns holds
  tab.where("(SPEED > 5) & (ACC_ACTIVE == 0)")
  tab.where("STOPPING == 1").runs()                # stretches of consecutive rows, one row each
  crz.asof(cam, ["LAS_FAULT"], max_age=0.6)        # each row with another message's latest LAS_FAULT, and its age
  tab.meta                                         # provenance: segments, DBC sources, commits

Expressions are numpy over the columns by name, with np, and no builtins.

A route's rows carry "segment" (an index into meta["segments"]) and "_row", their position in the table as first
built. runs() joins rows whose _row follow each other in the same segment (and src): each run's segment, src, start
and end time, duration, number of rows, and with meta["segment_starts"] its start within the segment.
"""
import numpy as np


class Table:
  """columns of equal length by name (tab["SPEED"], tab.names), and meta: where the rows came from"""

  def __init__(self, columns: dict[str, np.ndarray], meta: dict | None = None):
    lengths = {len(v) for v in columns.values()}
    if len(lengths) > 1:
      raise ValueError(f"columns of different lengths: { {k: len(v) for k, v in columns.items()} }")
    self.columns = {k: np.asarray(v) for k, v in columns.items()}
    self.meta = dict(meta or {})

  @property
  def names(self) -> list[str]:
    return list(self.columns)

  def __getitem__(self, name: str) -> np.ndarray:
    return self.columns[name]

  def __contains__(self, name: str) -> bool:
    return name in self.columns

  def __len__(self) -> int:
    return len(next(iter(self.columns.values()))) if self.columns else 0

  def __repr__(self) -> str:
    return f"Table({len(self)} rows: {', '.join(self.names)})"

  def where(self, expr: str) -> "Table":
    """the rows where expr holds: a Python expression over the columns by name, a whole column at a time, with np
    available. Combine conditions with ``&`` and ``|``, each in brackets. ValueError when it isn't a condition on
    every row"""
    mask = eval(expr, {"__builtins__": {}, "np": np}, dict(self.columns))  # the user's own query, not a sandbox
    mask = np.asarray(mask)
    if mask.dtype != bool or mask.shape != (len(self),):
      raise ValueError(f"{expr!r} is not a condition on every row (got {mask.dtype} {mask.shape})")
    return Table({k: v[mask] for k, v in self.columns.items()}, self.meta)

  def runs(self) -> "Table":
    """the stretches of consecutive rows (by _row, within a segment and src), one row each: segment, src, start,
    end, duration, rows, and start_in_segment where the segments' start times are known"""
    missing = [k for k in ("t", "segment", "_row") if k not in self]
    if missing:
      raise ValueError(f"runs() needs the columns {missing}: a table from a Route or Segment has them")
    n = len(self)
    row, seg, t = self["_row"], self["segment"], self["t"]
    src = self.columns.get("src")
    first = np.ones(n, bool)
    first[1:] = (np.diff(row) != 1) | (seg[1:] != seg[:-1])
    if src is not None:
      first[1:] |= src[1:] != src[:-1]
    starts = np.flatnonzero(first)
    ends = np.append(starts[1:], n)[:len(starts)] - 1
    cols = {"segment": seg[starts]}
    if src is not None:
      cols["src"] = src[starts]
    cols |= {"start": t[starts], "end": t[ends], "duration": t[ends] - t[starts], "rows": ends - starts + 1}
    if "segment_starts" in self.meta:
      cols["start_in_segment"] = t[starts] - np.asarray(self.meta["segment_starts"], np.float64)[seg[starts]]
    return Table(cols, self.meta)

  def asof(self, other: "Table", columns=None, max_age: float | None = None, prefix: str = "") -> "Table":
    """these rows with other's latest values at or before each, from the same segment: its columns (all its own by
    default) and how old they are, as <prefix><columns> and <prefix><label>_age (label the message or event). A row
    with no such value, or one older than max_age seconds, gets NaN (None in a column of text). meta["joined"]
    records each join: from what, through which DBCs, the columns added"""
    if "src" in other and len(np.unique(other["src"])) > 1:
      raise ValueError(f"{_label(other)} is on several src {np.unique(other['src']).tolist()}: pick one")
    if ("segment" in self) != ("segment" in other) or self.meta.get("segments") != other.meta.get("segments"):
      raise ValueError("asof joins tables of the same segments (of one Route)")
    columns = list(columns) if columns is not None else [k for k in other.names if k not in _BOOKKEEPING]
    if unknown := [k for k in columns if k not in other]:
      raise KeyError(f"no column {unknown} in {_label(other)}; there are {other.names}")
    names = {k: f"{prefix}{k}" for k in columns} | {"_age": f"{prefix}{_label(other)}_age"}
    if taken := [v for v in names.values() if v in self]:
      raise ValueError(f"{taken} are columns already: give a prefix")

    n = len(self)
    found = np.full(n, -1)
    age = np.full(n, np.nan)
    groups = np.unique(self["segment"]) if "segment" in self else [None]
    for g in groups:
      rows = np.flatnonzero(self["segment"] == g) if g is not None else np.arange(n)
      theirs = np.flatnonzero(other["segment"] == g) if g is not None else np.arange(len(other))
      t_other = other["t"][theirs]
      i = np.searchsorted(t_other, self["t"][rows], side="right") - 1  # the last at or before
      has = i >= 0
      a = self["t"][rows] - t_other[np.maximum(i, 0)] if len(theirs) else np.full(len(rows), np.inf)
      if max_age is not None:
        has &= a <= max_age
      found[rows[has]] = theirs[i[has]]
      age[rows[has]] = a[has]

    cols = dict(self.columns)
    has = found >= 0
    for k in columns:
      v = other[k]
      numeric = v.dtype.kind in "biuf"
      out = np.full(n, np.nan) if numeric else np.full(n, None, object)
      out[has] = v[found[has]]
      cols[names[k]] = out
    cols[names["_age"]] = age
    joined = {"from": _label(other), "dbc": other.meta.get("dbc"), "columns": list(names.values()), "max_age": max_age}
    return Table(cols, self.meta | {"joined": [*self.meta.get("joined", []), joined]})


_BOOKKEEPING = ("t", "segment", "src", "_row", "checksum_ok", "counter_ok")


def _label(tab: Table) -> str:
  return str(tab.meta.get("message") or tab.meta.get("event") or "other")


def concat(tables: list[Table], meta: dict | None = None) -> Table:
  """the tables' rows one after another; every table has the same columns"""
  if not tables:
    return Table({}, meta)
  names = tables[0].names
  for tab in tables[1:]:
    if tab.names != names:
      raise ValueError(f"different columns: {names} and {tab.names}")
  return Table({k: np.concatenate([tab[k] for tab in tables]) for k in names}, meta)
