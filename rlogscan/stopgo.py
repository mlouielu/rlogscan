"""Stop and go on a route: each stop found, and a page to see what led to it and to the resume.

  stops = find_stops(route)                    # [{"t0", "t1", "segment", ...}], from carState
  page, stops = view(route)                    # the stopgo page: the stops listed, panels over the whole route

A stop is a stretch of carState.standstill, joined across segment boundaries. Each is described by what ended it
(openpilot resuming, the driver's gas, or nothing: the route ended or long control was off) and flagged by what
happened around it: long control disengaging, the driver braking, and from the car's CAN, its radar falling silent
or reporting an error.

The panels are openpilot's (carState, carControl, longitudinalPlan, radarState), the same on every car, and the
car's own CAN for the brands listed in CAN_PANELS; a signal the log or DBC lacks is left out and named in the page's
notes. Speeds are in m/s and accelerations in m/s², so a panel's series share one axis.
"""
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

import numpy as np

from rlogscan.plot import LANES, LINES, Panel, Series, timeline

WINDOW = 15.0  # s shown either side of a stop
GAS_BEFORE_RESUME = 1.0  # s: gas pressed this close before the car moves is the driver resuming
SILENT = 0.5  # s without the radar's frames: a dropout


class Event(NamedTuple):
  """an openpilot event's field: path into the event (e.g. ("leadOne",)), the field, a name for the page"""
  event: str
  path: tuple
  field: str
  scale: float = 1.0
  zero_is_none: bool = False  # 0 means "no value", as a lead's dRel without a lead

  @property
  def name(self):
    return ".".join([self.event, *self.path, self.field])


class Can(NamedTuple):
  """a CAN signal on a src (None: every src the message is on, a series each), its value scaled"""
  message: str
  signal: str
  src: int | None = 0
  scale: float = 1.0
  unit_note: str = ""


# panels: (title, unit, kind, items)
OPENPILOT_PANELS = [
  ("Speed", "m/s", LINES, [Event("carState", (), "vEgo"), Event("radarState", ("leadOne",), "vLead")]),
  ("Lead distance", "m", LINES, [Event("radarState", ("leadOne",), "dRel", zero_is_none=True)]),
  ("Acceleration", "m/s²", LINES, [Event("longitudinalPlan", (), "aTarget"),
                                   Event("carControl", ("actuators",), "accel"),
                                   Event("carState", (), "aEgo")]),
  ("openpilot state", "", LANES, [Event("carControl", (), "longActive"), Event("longitudinalPlan", (), "shouldStop"),
                                  Event("carState", (), "standstill"), Event("carState", ("cruiseState",), "enabled"),
                                  Event("carState", ("cruiseState",), "standstill"),
                                  Event("carState", (), "gasPressed"), Event("carState", (), "brakePressed")]),
]

# per brand, the car's CAN: the series go into the panels of the same title, or new ones; "Frames arriving" lanes
# show where each message falls silent
CAN_PANELS = {
  "MAZDA": [
    ("Speed", "m/s", LINES, [Can("ENGINE_DATA", "SPEED", 0, 1 / 3.6, "km/h ÷ 3.6")]),
    ("Acceleration", "m/s²", LINES, [Can("CRZ_INFO", "ACCEL_CMD", 128), Can("CRZ_INFO", "ACCEL_CMD", 0)]),
    ("Pedals", "", LINES, [Can("ENGINE_DATA", "PEDAL_GAS", 0)]),
    ("Brake pressure", "", LINES, [Can("BRAKE", "BRAKE_PRESSURE", 0)]),
    ("Car state (CAN)", "", LANES, [
      Can("CRZ_INFO", "ACC_ACTIVE", 128), Can("CRZ_INFO", "STOPPING", 128), Can("CRZ_INFO", "RESUME_UNLATCHING", 128),
      Can("CRZ_INFO", "ACC_ACTIVE", 0), Can("CRZ_INFO", "STOPPING", 0), Can("CRZ_INFO", "RESUME_UNLATCHING", 0),
      Can("CRZ_INFO", "ERROR_STATUS", 0), Can("CRZ_CTRL", "CRZ_ACTIVE", 0), Can("CRZ_CTRL", "RADAR_HAS_LEAD", 0),
      Can("CRZ_CTRL", "RADAR_LEAD_RELATIVE_DISTANCE", 0), Can("EPB", "HOLD_STATE", 0), Can("GEAR", "BRAKE_HOLD", 0),
      Can("PEDALS", "STANDSTILL", 0), Can("CRZ_BTNS", "RES", None)]),
  ],
}
HEALTH = {"MAZDA": [("CRZ_INFO", 0), ("CRZ_INFO", 128), ("CRZ_INFO", 130), ("CRZ_CTRL", 0), ("RADAR_DISTANCE", 0),
                    ("ENGINE_DATA", 0)]}
RADAR = {"MAZDA": [("CRZ_INFO", 0)]}  # the messages whose silence is the radar's dropout
RADAR_ERROR = {"MAZDA": ("CRZ_INFO", "ERROR_STATUS", 0)}  # a change in it is flagged


def _src_name(src: int) -> str:
  if src >= 192:
    return f"src {src}, rejected"
  if src >= 128:
    return f"src {src}, openpilot's"
  return f"src {src}"


def _events(route, items: list[Event]) -> dict[Event, tuple[np.ndarray, np.ndarray]]:
  """the events' fields over the route: each segment read once, in threads; a field the log lacks is absent"""
  groups: dict[tuple, list[str]] = {}
  for e in items:
    groups.setdefault((e.event, e.path), [])
    if e.field not in groups[(e.event, e.path)]:
      groups[(e.event, e.path)].append(e.field)

  def one(seg):
    log = seg.log()
    out = {}
    for (event, path), fields in groups.items():
      for f in fields:  # one at a time: a field one cereal lacks mustn't lose the others
        try:
          out[(event, path, f)] = log.get(event, [f], path=list(path))
        except ValueError:
          pass
    return out

  with ThreadPoolExecutor(8) as pool:
    per_segment = list(pool.map(one, route.segments))
  found = {}
  for e in items:
    parts = [p[(e.event, e.path, e.field)] for p in per_segment if (e.event, e.path, e.field) in p]
    if parts and sum(len(t) for t, _ in parts):
      t = np.concatenate([t for t, _ in parts])
      v = np.concatenate([a[:, 0] for _, a in parts]).astype(np.float64) * e.scale
      if e.zero_is_none:
        v[v == 0] = np.nan
      found[e] = (t, v)
  return found


def _brand(route) -> str | None:
  for seg in route.segments:
    try:
      platform = seg.selection.platform
    except ValueError:
      continue
    if platform:
      return platform.split("_")[0]
  return None


STOP_EVENTS = [Event("carState", (), "standstill"), Event("carState", (), "vEgo"),
               Event("carState", (), "gasPressed"), Event("carState", (), "brakePressed"),
               Event("carControl", (), "longActive")]


def find_stops(route, events=None) -> list[dict]:
  """the route's stops, from carState.standstill: t0 and t1 (when the car moved again, or the route ended) in route
  time, the segment and time in it, and what ended it"""
  need = STOP_EVENTS
  ev = events if events is not None else _events(route, need)
  if need[0] not in ev:
    return []
  t, still = ev[need[0]]
  edges = np.diff(np.concatenate([[0], (still > 0).astype(int), [0]]))
  starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)  # ends: the first row moving again
  seg_starts = [seg.start for seg in route.segments]

  def at(e, x, default=np.nan):
    if e not in ev:
      return default
    et, v = ev[e]
    i = np.searchsorted(et, x, side="right") - 1
    return v[i] if i >= 0 else default

  def during(e, a, b):
    if e not in ev:
      return np.array([])
    et, v = ev[e]
    return v[(et >= a) & (et <= b)]

  out = []
  for a, b in zip(starts, ends, strict=True):
    t0 = float(t[a])
    ended = b < len(t)
    t1 = float(t[b]) if ended else float(t[-1])
    g = int(np.searchsorted(seg_starts, t0, side="right") - 1)
    stop = {"t0": t0, "t1": t1, "segment": route.segments[g].name, "in_segment": t0 - seg_starts[g],
            "hold": t1 - t0, "long_active": bool(at(need[4], t0, 0) > 0), "ended": ended}
    if not ended:
      stop["resumed_by"] = "route ended"
    elif (during(need[2], t1 - GAS_BEFORE_RESUME, t1) > 0).any():
      stop["resumed_by"] = "driver (gas)"
    elif at(need[4], t1, 0) > 0:
      stop["resumed_by"] = "openpilot"
    else:
      stop["resumed_by"] = "not engaged"
    if ended and need[1] in ev:
      vt, v = ev[need[1]]
      moving = vt[(vt > t1) & (vt < t1 + 10) & (v > 1.0)]
      stop["to_1_m_s"] = float(moving[0] - t1) if len(moving) else None
    flags = []
    active = during(need[4], t0 - 2, t1 + 5)
    if len(active) and (np.diff(active) < 0).any():
      flags.append("long control disengaged")
    if (during(need[3], t0, t1) > 0).any():
      flags.append("driver braked")
    stop["flags"] = flags
    out.append(stop)
  return out


def _can_flags(route, brand, stops):
  """flags from the car's CAN: its radar silent, or its error status changing, within a stop's window"""
  for message, src in RADAR.get(brand, []):
    try:
      t = route.msg(message, src)["t"]
    except (KeyError, ValueError):
      continue
    gaps = np.flatnonzero(np.diff(t) > SILENT)
    for st in stops:
      a, b = st["t0"] - WINDOW, st["t1"] + WINDOW
      for i in gaps:
        if t[i + 1] >= a and t[i] <= b:
          st["flags"].append(f"radar {message} silent {t[i + 1] - t[i]:.1f} s at {t[i] - st['t0']:+.1f} s")
  if brand in RADAR_ERROR:
    message, signal, src = RADAR_ERROR[brand]
    try:
      tab = route.msg(message, src)
    except (KeyError, ValueError):
      return
    t, v = tab["t"], tab[signal]
    for st in stops:
      w = (t >= st["t0"] - WINDOW) & (t <= st["t1"] + WINDOW)
      x = v[w][~np.isnan(v[w])].astype(int)
      changes = x[np.concatenate([[True], x[1:] != x[:-1]])].tolist() if len(x) else []  # in order
      if len(changes) > 1:
        st["flags"].append(f"{message}.{signal} {' → '.join(str(c) for c in changes)}")


def view(route, title: str | None = None) -> tuple[str, list[dict]]:
  """the stopgo page of a route, and its stops"""
  from rlogscan.decode import load_dbc, value_names
  brand = _brand(route)
  items = [e for _, _, _, es in OPENPILOT_PANELS for e in es]
  ev = _events(route, list(dict.fromkeys(items + STOP_EVENTS)))
  notes = [f"not in this log: {e.name}" for e in items if e not in ev]

  panels: dict[str, Panel] = {}
  for title_, unit, kind, es in OPENPILOT_PANELS:
    panels[title_] = Panel(title_, unit, kind, [Series(e.name, "openpilot", *ev[e]) for e in es if e in ev])

  msgs: dict = {}

  def msg(message):
    if message not in msgs:
      try:
        msgs[message] = route.msg(message)
      except (KeyError, ValueError) as e:
        msgs[message] = e
    return msgs[message]

  names: dict = {}
  for title_, unit, kind, cs in CAN_PANELS.get(brand, []):
    panel = panels.setdefault(title_, Panel(title_, unit, kind, []))
    for c in cs:
      tab = msg(c.message)
      if isinstance(tab, Exception):
        notes.append(f"{c.message}: {tab.args[0] if tab.args else tab}")
        continue
      if c.signal not in tab:
        notes.append(f"not in the DBC: {c.message}.{c.signal}")
        continue
      labels = None
      for d in tab.meta.get("dbc", []):  # the value names of the DBC that decoded it
        source = d["name"] if d["file"].startswith("generated:") else d["file"]
        if source not in names:
          names[source] = value_names(source)
        address = load_dbc(source).name_to_msg[tab.meta["message"]].address
        labels = labels or names[source].get((address, c.signal))
      srcs = sorted(set(tab["src"].tolist())) if c.src is None else [c.src]
      for s in srcs:
        rows = tab["src"] == s
        if not rows.any():
          notes.append(f"no {c.message} on src {s}")
          continue
        name = f"{c.message}.{c.signal}" + (f" ({c.unit_note})" if c.unit_note else "")
        panel.series.append(Series(name, _src_name(s), tab["t"][rows], tab[c.signal][rows] * c.scale, labels))
  health = []
  for message, src in HEALTH.get(brand, []):
    tab = msg(message)
    if isinstance(tab, Exception) or not (tab["src"] == src).any():
      continue
    t = tab["t"][tab["src"] == src]
    health.append(Series(message, _src_name(src), t, np.ones(len(t))))
  if health:
    panels["Frames arriving"] = Panel("Frames arriving", "", LANES, health)
  if brand not in CAN_PANELS:
    notes.append(f"no CAN panels for {brand or 'this car'}: openpilot's own fields only")

  stops = find_stops(route, ev)
  _can_flags(route, brand, stops)
  rows = []
  for st in stops:
    to1 = st.get("to_1_m_s")
    rows.append({"t0": st["t0"], "t1": st["t1"], "cells": {
      "segment": st["segment"], "at": f"{st['in_segment']:.1f} s", "hold": f"{st['hold']:.1f} s",
      "engaged": "yes" if st["long_active"] else "no", "resumed by": st["resumed_by"],
      "to 1 m/s": "-" if to1 is None else f"{to1:.1f} s", "flags": "; ".join(st["flags"]) or "-"}})
  starts = [seg.start for seg in route.segments]
  page = timeline(list(panels.values()), starts, [seg.name for seg in route.segments],
                  title or f"stop and go: {route.segments[0].name.rsplit('--', 1)[0]}", rows, notes)
  return page, stops
