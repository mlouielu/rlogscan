"""A platform's commaCarSegments segments: downloaded once, mapped in parallel, checked message by message.

  cx5 = CarSegments("MAZDA_CX5_2022", root="/data/ccs")      # root, or RLOGSCAN_CCS; or a list of platforms
  cx5 = CarSegments("MAZDA_CX5_2022", n=200, seed=0)         # a sample: n segments, the first n without a seed
  failed = cx5.download()                                     # {segment: error}; present files are skipped
  results, errors = cx5.map(fn)                               # fn(Segment) for every downloaded segment
  chk = cx5.check("CRZ_CTRL", src=0)                          # chk.summary, chk.signals, chk.per_segment
  print(chk.markdown())
  stats(ccs.fetch("8a9dac95d24c4e8d/2025-04-15--07-27-00/2"))  # seconds, events, CAN frames, bytes of one segment
  got, errors = cached_stats(ccs.downloaded())                 # the same by name, each log read only once

map runs in threads (the reader and zstd release the GIL), 8 by default, past which it gets no faster; a segment
whose fn raises is reported in errors, the others go on. check summarises each segment's rows of the message (as
Route.msg gives them, its DBCs chosen from the segment's own carParams unless dbc= overrides) and combines them:
frames, checksum pass rate, counter continuity, the worst segment, each src's rate in Hz and longest gap between
frames (between the rows kept, when prepare filters them), and per signal its range, the share of segments where it
changes, and its values when there are few. Results cite public segment names (dongle/route/segment).
"""
import random
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from rlogscan import ccs
from rlogscan.reader import Log
from rlogscan.route import Route, Segment, segment_key
from rlogscan.table import Table

WORKERS = 8
MAX_VALUES = 64  # distinct values kept per signal; past it only "many"


class CarSegments:
  """a platform's commaCarSegments (or several platforms'), in root (else RLOGSCAN_CCS): all of them, n sampled
  with seed, or the segments named. dbc overrides the DBCs, as dbcs.select takes them"""

  def __init__(self, platforms, root=None, n=None, seed=None, dbc=None, segments=None):
    self.platforms = [platforms] if isinstance(platforms, str) else list(platforms)
    self.root = ccs.cache_root(root)
    self.dbc = dbc
    db = ccs.database(root)
    unknown = [p for p in self.platforms if p not in db]
    if unknown:
      raise KeyError(f"not in the CCS index: {unknown}")
    self.platform_of = {s: p for p in self.platforms for s in db[p]}
    names = list(self.platform_of)
    if segments is not None:
      missing = [s for s in segments if s not in self.platform_of]
      if missing:
        raise ValueError(f"not {', '.join(self.platforms)} segments in the CCS index: {missing}")
      names = list(segments)
    if n is not None:
      names = names[:n] if seed is None else random.Random(seed).sample(names, min(n, len(names)))
    self.segments = names

  def __len__(self) -> int:
    return len(self.segments)

  def download(self, workers=ccs.WORKERS) -> dict[str, str]:
    """the segments not yet in the root, downloaded: {segment: error} for those that failed"""
    return ccs.download(self.segments, self.root, workers=workers)[1]

  def present(self) -> list[str]:
    """the segments already downloaded"""
    return [s for s in self.segments if ccs.local_path(s, self.root).is_file()]

  def map(self, fn, workers=WORKERS) -> tuple[dict, dict[str, str]]:
    """fn(Segment) for every downloaded segment: ({segment: result}, {segment: error})"""
    return map_segments([Segment(ccs.local_path(s, self.root), self.dbc) for s in self.present()], fn, workers)

  def check(self, message, src=None, dbc=None, workers=WORKERS, prepare=None) -> "Check":
    """the message checked over every downloaded segment, as check_segments"""
    return check_segments([Segment(ccs.local_path(s, self.root), self.dbc) for s in self.present()], message, src,
                          dbc, workers, self.platform_of, prepare)


def stats(path) -> dict:
  """a downloaded segment at a glance: seconds from its first event to its last, events and CAN frames (initData
  left out, as Log.span does), and bytes on disk"""
  log = Log(path)
  t0, t1, events = log.span()
  return {"seconds": t1 - t0, "events": events, "frames": len(log.can().t), "bytes": Path(path).stat().st_size}


def cached_stats(segments, root=None, workers=WORKERS) -> tuple[dict[str, dict], dict[str, str]]:
  """stats of downloaded CCS segments by name, each log read once: kept in the cache under root with the file's size
  and mtime, so a file replaced is read again. ({segment: stats}, {segment: error})"""
  cache = ccs.load_cache("stats.json", root)
  out, todo = {}, {}
  for s in segments:
    st = ccs.local_path(s, root).stat()
    key = [st.st_size, st.st_mtime_ns]
    if cache.get(s, {}).get("key") == key:
      out[s] = cache[s]["stats"]
    else:
      todo[s] = key

  def one(s):
    try:
      return s, stats(ccs.local_path(s, root)), None
    except Exception as e:  # noqa: BLE001 - reported per segment, the others go on
      return s, None, f"{type(e).__name__}: {e}"

  errors = {}
  with ThreadPoolExecutor(max_workers=workers) as pool:
    for s, st, error in pool.map(one, todo):
      if error is None:
        out[s] = st
        cache[s] = {"key": todo[s], "stats": st}
      else:
        errors[s] = error
  if len(errors) < len(todo):  # something newly read
    ccs.save_cache("stats.json", cache, root)
  return out, errors


def map_segments(segments: list[Segment], fn, workers=WORKERS) -> tuple[dict, dict[str, str]]:
  """fn(segment) for each, in threads: ({name: result}, {name: error}), a failure not stopping the others"""
  def one(seg):
    try:
      return seg.name, fn(seg), None
    except Exception as e:  # noqa: BLE001 - reported per segment, the others go on
      return seg.name, None, f"{type(e).__name__}: {e}"

  results, errors = {}, {}
  with ThreadPoolExecutor(max_workers=workers) as pool:
    for name, result, error in pool.map(one, segments):
      if error is None:
        results[name] = result
      else:
        errors[name] = error
  return results, errors


def check_segments(segments: list[Segment], message, src=None, dbc=None, workers=WORKERS,
                   platform_of: dict[str, str] | None = None, prepare=None) -> "Check":
  """check over any segments (a route's too); platforms from each segment's carParams unless given. prepare(tab,
  route), when given, makes the rows checked of each segment's: e.g. other messages joined, and a where"""
  def one(seg):
    r = Route([seg.path], seg.dbc)
    tab = r.msg(message, src, dbc)
    return _summarise(prepare(tab, r) if prepare else tab)

  results, errors = map_segments(segments, one, workers)
  if platform_of is None:
    platform_of = {name: (r["meta"].get("platforms") or ["?"])[0] for name, r in results.items()}
  return Check.combine(message, src, results, errors, platform_of)


def _summarise(tab: Table) -> dict:
  signals = [k for k in tab.names if k not in ("t", "segment", "src", "_row", "checksum_ok", "counter_ok")]
  out = {"rows": len(tab), "srcs": sorted(set(tab["src"].tolist())), "meta": tab.meta, "signals": {}, "rate": {}}
  for s in out["srcs"]:
    # frames over their span, not the median interval: frames share the time of the CAN batch they came in, so a
    # message faster than the batches has intervals of 0. A dropout shows as the longest interval
    t = tab["t"][tab["src"] == s]
    if len(t) > 1 and t[-1] > t[0]:
      out["rate"][s] = ((len(t) - 1) / float(t[-1] - t[0]), float(np.diff(t).max()))
  for k in ("checksum_ok", "counter_ok"):
    if k in tab:
      out[k] = int(tab[k].sum())
  for k in signals:
    v = tab[k][~np.isnan(tab[k])]
    values = np.unique(v)
    out["signals"][k] = {"min": float(v.min()) if len(v) else np.nan, "max": float(v.max()) if len(v) else np.nan,
                         "changes": len(values) > 1, "values": values.tolist() if len(values) <= MAX_VALUES else None}
  return out


def _objects(items: list) -> np.ndarray:
  """a 1-d object array of the items, lists kept whole (np.array would make lists of one length a 2-d array)"""
  out = np.empty(len(items), object)
  for i, x in enumerate(items):
    out[i] = x
  return out


def _rate(ok, rows):
  return ok / rows if rows else np.nan


@dataclass
class Check:
  message: str
  summary: dict
  signals: Table
  per_segment: Table
  errors: dict[str, str] = field(default_factory=dict)
  meta: dict = field(default_factory=dict)

  @classmethod
  def combine(cls, message, src, results: dict[str, dict], errors: dict[str, str], platform_of) -> "Check":
    names = sorted(results, key=segment_key)
    seen = [s for s in names if results[s]["rows"]]
    rows = np.array([results[s]["rows"] for s in names], np.int64)

    def column(key):
      return np.array([_rate(results[s][key], results[s]["rows"]) if key in results[s] else np.nan for s in names])

    per_segment = Table({"segment": np.array(names, object), "platform": np.array([platform_of[s] for s in names],
                                                                                 object),
                         "rows": rows, "checksum_ok": column("checksum_ok"), "counter_ok": column("counter_ok"),
                         "max_gap": np.array([max((g for _, g in results[s].get("rate", {}).values()), default=np.nan)
                                              for s in names])})

    summary = {"message": message, "src": src, "segments": len(names), "with_message": len(seen),
               "frames": int(rows.sum()), "errors": len(errors)}
    for key in ("checksum_ok", "counter_ok"):
      ok = sum(results[s].get(key, 0) for s in seen)
      has = [s for s in seen if key in results[s]]
      summary[key] = _rate(ok, sum(results[s]["rows"] for s in has)) if has else None
    worst = None  # (its lower rate of the two, segment), for a segment below 100 %
    for i, name in enumerate(names):
      r = [x for x in (per_segment["checksum_ok"][i], per_segment["counter_ok"][i]) if not np.isnan(x)]
      if rows[i] and r and min(r) < 1 and (worst is None or min(r) < worst[0]):
        worst = (min(r), name)
    summary["worst"], summary["worst_ok"] = (worst[1], worst[0]) if worst else (None, None)
    # per src: the median of the segments' rates, and the longest gap of any, with its segment
    summary["rate"] = {}
    for src_ in sorted({k for s in seen for k in results[s].get("rate", {})}):
      per = {s: results[s]["rate"][src_] for s in seen if src_ in results[s].get("rate", {})}
      gap_in = max(per, key=lambda s: per[s][1])
      summary["rate"][src_] = {"hz": float(np.median([hz for hz, _ in per.values()])), "max_gap": per[gap_in][1],
                               "max_gap_in": gap_in}

    sig_names = list(results[seen[0]]["signals"]) if seen else []
    sigs = {"signal": [], "min": [], "max": [], "changes": [], "values": []}
    for k in sig_names:
      per = [results[s]["signals"][k] for s in seen]
      values = None if any(p["values"] is None for p in per) else sorted(set().union(*(p["values"] for p in per)))
      sigs["signal"].append(k)
      sigs["min"].append(np.nanmin([p["min"] for p in per]))
      sigs["max"].append(np.nanmax([p["max"] for p in per]))
      sigs["changes"].append(sum(p["changes"] for p in per) / len(per))
      sigs["values"].append(values if values is not None and len(values) <= MAX_VALUES else None)
    signals = Table({k: _objects(v) if k in ("signal", "values") else np.array(v, np.float64) for k, v in sigs.items()})

    first = results[seen[0]]["meta"] if seen else {}
    meta = {k: first.get(k) for k in ("message", "dbc", "opendbc_commit", "cereal")}
    meta["platforms"] = sorted({platform_of[s] for s in names})
    meta["segments"] = names
    return cls(first.get("message", message), summary, signals, per_segment, dict(errors), meta)

  def markdown(self, max_values=8) -> str:
    """the check as rlogscan check prints it: rates, gaps, checksum and counter rates, and a row per signal with
    up to max_values of its values"""
    s = self.summary

    def pct(r):
      return "n/a" if r is None or np.isnan(r) else f"{100 * r:.2f} %"

    lines = [f"**{self.message}** on {', '.join(self.meta['platforms'])}: {s['with_message']} of {s['segments']} "
             f"segments, {s['frames']} frames" + (f" (src {s['src']})" if s["src"] is not None else ""),
             "", f"checksum ok {pct(s['checksum_ok'])}, counter continuous {pct(s['counter_ok'])}"
             + (f", worst `{s['worst']}` ({pct(s['worst_ok'])})" if s["worst"] else "")
             + (f"; {s['errors']} errors" if s["errors"] else "")]
    rates = [f"src {src}: {r['hz']:.1f} Hz, longest gap {r['max_gap']:.3f} s (`{r['max_gap_in']}`)"
             for src, r in s.get("rate", {}).items()]
    if rates:
      lines += ["", "rate " + "; ".join(rates)]
    lines += ["", "| signal | min | max | changes in | values |", "|---|---|---|---|---|"]
    for i, name in enumerate(self.signals["signal"]):
      values = self.signals["values"][i]
      shown = "many" if values is None else ", ".join(f"{v:g}" for v in values[:max_values]) + (
        ", ..." if len(values) > max_values else "")
      lines.append(f"| {name} | {self.signals['min'][i]:g} | {self.signals['max'][i]:g} | "
                   f"{pct(self.signals['changes'][i])} | {shown} |")
    dbcs = ", ".join(f"{d['name']} ({d['sha256'][:12]})" for d in self.meta.get("dbc") or [])
    commit = (self.meta.get("opendbc_commit") or "?")[:12]
    lines += ["", f"DBC {dbcs}, opendbc {commit}, {len(self.meta['segments'])} segments"]
    return "\n".join(lines)
