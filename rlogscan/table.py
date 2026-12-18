"""Results: named numpy columns of one length, and where they came from.

  tab["t"], tab["STOPPING"], len(tab), tab.names
  tab.where("STOPPING == 1")                       # the rows where an expression of the columns holds
  tab.where("(SPEED > 5) & (ACC_ACTIVE == 0)")
  tab.where("STOPPING == 1").runs()                # stretches of consecutive rows, one row each
  tab.meta                                         # provenance: segments, DBC sources, commits

Expressions are numpy over the columns by name, with np, and no builtins.

A route's rows carry "segment" (an index into meta["segments"]) and "_row", their position in the table as first
built. runs() joins rows whose _row follow each other in the same segment (and src): each run's segment, src, start
and end time, duration, number of rows, and with meta["segment_starts"] its start within the segment.
"""
import numpy as np


class Table:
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
    mask = eval(expr, {"__builtins__": {}, "np": np}, dict(self.columns))  # the user's own query, not a sandbox
    mask = np.asarray(mask)
    if mask.dtype != bool or mask.shape != (len(self),):
      raise ValueError(f"{expr!r} is not a condition on every row (got {mask.dtype} {mask.shape})")
    return Table({k: v[mask] for k, v in self.columns.items()}, self.meta)

  def runs(self) -> "Table":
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


def concat(tables: list[Table], meta: dict | None = None) -> Table:
  """the tables' rows one after another; every table has the same columns"""
  if not tables:
    return Table({}, meta)
  names = tables[0].names
  for tab in tables[1:]:
    if tab.names != names:
      raise ValueError(f"different columns: {names} and {tab.names}")
  return Table({k: np.concatenate([tab[k] for tab in tables]) for k in names}, meta)
