"""Stop and go on a route: each stop found, its chain of milestones timed, and a card per stop to read it by.

  data = load(route)                           # every signal the cards read, each segment read once
  stops = find_stops(route, data.series)       # [{"t0", "t1", "segment", ...}], from carState
  card = describe(stop, data)                  # milestones, the go and its wavers, who launched, delays, flags
  page, cards = view(route)                    # the stopgo page: a summary table, then a card per stop

A stop is a stretch of carState.standstill, joined across segment boundaries. A log without carState (a
commaCarSegments one, CAN only) gets standstill, speed, gas and brake from CAN as the car port reads them, so stock
cruise's stops, held and launched by the radar, read the same way. A stop's card answers three questions:
who held the car and from when; who asked to go, when, and whether the request wavered (shouldStop going back up
before the car moved); and how long each link took from that request to the car moving, a late or missing link
marked. openpilot's milestones (the planner, long control, the driver, cruise) are the same on every car; a brand's
(its stop bits, its radar, its body hold) are data in BRAND_MILESTONES and BRAND_ROWS, Mazda's for now.

The card's charts are lanes grouped by actor in causal order (driver, planner, long control, openpilot on the wire,
radar, cruise, body, car), with plain labels and the signal's name on hover, timed from the stop's standstill and
from its go. Above the body, the hold as each sender asks it: openpilot's and the radar's bits side by side. Values
no DBC signal covers (the camera's close object, the radar's nearest track) are read from raw frames by RAW.
"""
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

import numpy as np

from rlogscan.route import segment_key

GAS_BEFORE_RESUME = 1.0  # s: gas pressed this close before the car moves is the driver resuming
STOP_WINDOW = (-6.0, 7.0)  # s around the standstill
LAUNCH_BEFORE = 1.5  # s before the go
AFTER_GO = 25.0  # s after the go, by default: long enough to see the radar back and openpilot rejoin
SHORT_STOP = 8.0  # s: a stop shorter than this gets one chart, standstill to moving
SILENCED_AGAIN = 3.0  # s: the radar silenced again this soon after its release is flagged


class Event(NamedTuple):
  """an openpilot event's field: path into the event (e.g. ("actuators",)), the field"""
  event: str
  path: tuple
  field: str

  @property
  def name(self):
    return ".".join([self.event, *self.path, self.field])


class Can(NamedTuple):
  """a CAN signal on a src"""
  message: str
  signal: str
  src: int

  @property
  def name(self):
    return f"{self.message}.{self.signal} (src {self.src})"


class Uds(NamedTuple):
  """the diagnostic requests sent to an address on a src: 10 02 opens a session (and silences the ECU), 3E keeps
  it, 10 01 closes it"""
  address: int
  src: int

  @property
  def name(self):
    return f"UDS to {self.address:#x} (src {self.src})"


class Frames(NamedTuple):
  """a message arriving on a src: 1 per frame, so its silences show"""
  message: str
  src: int

  @property
  def name(self):
    return f"{self.message} frames (src {self.src})"


class Raw(NamedTuple):
  """a value read from raw frames where no DBC signal says it: the decoder's name in RAW, the addresses, the src"""
  decoder: str
  addresses: tuple
  src: int

  @property
  def name(self):
    return f"{self.decoder} from {', '.join(f'{a:#x}' for a in self.addresses)} (src {self.src})"


class Row(NamedTuple):
  group: str
  label: str
  source: Event | Can | Uds | Frames | Raw
  kind: str  # "state", "line" or "events"
  labels: dict | None = None
  zero: bool = True  # a line's y range takes in 0


LONG_STATES = {0: "off", 1: "pid", 2: "stopping", 3: "starting"}
UDS_NAMES = {1: "10 01 release", 2: "10 02 silence", 3: "3E keep"}
GROUPS = ["Driver", "Planner", "Long control", "openpilot on the wire", "Radar", "Cruise", "Hold asked, by sender",
          "Body", "Car"]

STANDSTILL, V_EGO = Event("carState", (), "standstill"), Event("carState", (), "vEgo")
A_EGO = Event("carState", (), "aEgo")
GAS, BRAKE = Event("carState", (), "gasPressed"), Event("carState", (), "brakePressed")
CRUISE = Event("carState", ("cruiseState",), "enabled")
SHOULD_STOP, A_TARGET = Event("longitudinalPlan", (), "shouldStop"), Event("longitudinalPlan", (), "aTarget")
LONG_ACTIVE = Event("carControl", (), "longActive")
LONG_STATE = Event("carControl", ("actuators",), "longControlState")
ACCEL = Event("carControl", ("actuators",), "accel")
STOP_EVENTS = [STANDSTILL, V_EGO, GAS, BRAKE, LONG_ACTIVE]

ROWS = [
  Row("Driver", "gas pressed", GAS, "state"),
  Row("Driver", "brake pressed", BRAKE, "state"),
  Row("Planner", "should stop", SHOULD_STOP, "state"),
  Row("Planner", "target accel (m/s²)", A_TARGET, "line"),
  Row("Long control", "active", LONG_ACTIVE, "state"),
  Row("Long control", "state", LONG_STATE, "state", LONG_STATES),
  Row("Long control", "accel command (m/s²)", ACCEL, "line"),
  Row("Cruise", "enabled", CRUISE, "state"),
  Row("Car", "standstill", STANDSTILL, "state"),
  Row("Car", "speed (m/s)", V_EGO, "line"),
  Row("Car", "accel (m/s²)", A_EGO, "line"),
]
BRAND_ROWS = {
  "MAZDA": [
    Row("Driver", "RES button", Can("CRZ_BTNS", "RES", 0), "state"),
    Row("Driver", "SET+ button", Can("CRZ_BTNS", "SET_P", 0), "state"),
    Row("Driver", "SET- button", Can("CRZ_BTNS", "SET_M", 0), "state"),
    Row("Driver", "CANCEL button", Can("CRZ_BTNS", "CAN_OFF", 0), "state"),
    Row("openpilot on the wire", "accel sent", Can("CRZ_INFO", "ACCEL_CMD", 128), "line"),
    Row("openpilot on the wire", "radar session", Uds(0x764, 128), "events", UDS_NAMES),
    Row("openpilot on the wire", "CANCEL sent", Can("CRZ_BTNS", "CAN_OFF", 128), "state"),
    Row("openpilot on the wire", "RES sent", Can("CRZ_BTNS", "RES", 128), "state"),
    Row("openpilot on the wire", "SET+ sent", Can("CRZ_BTNS", "SET_P", 128), "state"),
    Row("Radar", "frames arriving", Frames("CRZ_INFO", 0), "state"),
    Row("Radar", "error status", Can("CRZ_INFO", "ERROR_STATUS", 0), "state"),
    Row("Radar", "accel it sends", Can("CRZ_INFO", "ACCEL_CMD", 0), "line"),
    Row("Radar", "nearest track (m)", Raw("nearest_track", (0x361, 0x362, 0x363, 0x364), 0), "line"),
    Row("Radar", "camera close object n", Raw("close_object", (0x21D,), 2), "line", zero=False),
    Row("Cruise", "cruise active (CAN)", Can("CRZ_CTRL", "CRZ_ACTIVE", 0), "state"),
    # who has a cruise engaged, each party apart: a sender that is silent is a gap, one talking but not engaged a
    # pale "standby", so the radar silenced for a stop and back after the launch reads off the row
    Row("Cruise", "PCM cruise", Can("PEDALS", "ACC_ACTIVE", 0), "state", {0: "off", 1: "engaged"}),
    Row("Cruise", "radar MRCC", Can("CRZ_INFO", "ACC_ACTIVE", 0), "state", {0: "standby", 1: "engaged"}),
    Row("Cruise", "radar: set allowed", Can("CRZ_INFO", "ACC_SET_ALLOWED", 0), "state", {0: "no", 1: "allowed"}),
    Row("Cruise", "openpilot's ACC active", Can("CRZ_INFO", "ACC_ACTIVE", 128), "state",
        {0: "standby", 1: "engaged"}),
    # CRZ_INFO as openpilot sends it and as the radar does, each field in a pair: a stop only one sender carries the
    # bits for stands out, right above the body's answer
    *[Row("Hold asked, by sender", f"{label} ({who})", Can("CRZ_INFO", signal, src), "state")
      for label, signal in [("stop bits", "STOPPING"), ("stop bits 2", "STOPPING_2"),
                            ("unlatch pulse", "RESUME_UNLATCHING")]
      for who, src in [("openpilot", 128), ("radar", 0)]],
    Row("Body", "hold state", Can("EPB", "HOLD_STATE", 0), "state"),
    Row("Body", "brake hold", Can("GEAR", "BRAKE_HOLD", 0), "state"),
    Row("Body", "DSC brake active", Can("TRACTION", "BRAKE", 0), "state"),
    Row("Body", "PCM brake request", Can("CRZ_EVENTS", "BRAKE_REQUEST", 0), "state"),
  ],
}
BRAND_MILESTONES = {
  "MAZDA": {
    # by sender: openpilot's frames, and the radar's own (stock cruise, or openpilot's stops it plans itself)
    "stop_bits": {"openpilot": Can("CRZ_INFO", "STOPPING", 128), "radar": Can("CRZ_INFO", "STOPPING", 0)},
    "pulse": {"openpilot": Can("CRZ_INFO", "RESUME_UNLATCHING", 128), "radar": Can("CRZ_INFO", "RESUME_UNLATCHING", 0)},
    "cruise": Can("CRZ_CTRL", "CRZ_ACTIVE", 0),
    # a log without carState (commaCarSegments): carState's stop fields read from CAN as the car port reads them
    "car_state": {
      STANDSTILL: (Can("ENGINE_DATA", "SPEED", 0), lambda v: v <= 0.1),
      V_EGO: (Can("ENGINE_DATA", "SPEED", 0), lambda v: v / 3.6),
      GAS: (Can("ENGINE_DATA", "PEDAL_GAS", 0), lambda v: v > 0),
      BRAKE: (Can("PEDALS", "BRAKE_ON", 0), lambda v: v == 1),
    },
    "radar": Frames("CRZ_INFO", 0),
    "radar_error": Can("CRZ_INFO", "ERROR_STATUS", 0),
    "uds": Uds(0x764, 128),
    "hold": Can("EPB", "HOLD_STATE", 0),
    "hold_latched": 3, "hold_releasing": 5, "hold_idle": 2,
  },
}


# ***** loading *****

def _events(route, items: list[Event]) -> dict[Event, tuple[np.ndarray, np.ndarray]]:
  """the events' fields over the route: each segment read once, in threads, its CAN frames too while the log is
  open; a field the log lacks is absent"""
  def one(seg):
    log = seg.log()
    seg.load(log)
    out = {}
    for e in items:  # one at a time: a field one cereal lacks mustn't lose the others
      try:
        out[e] = log.get(e.event, [e.field], path=list(e.path))
      except ValueError:
        pass
    return out

  with ThreadPoolExecutor(8) as pool:
    per_segment = list(pool.map(one, route.segments))
  found = {}
  for e in items:
    parts = [p[e] for p in per_segment if e in p]
    if parts and sum(len(t) for t, _ in parts):
      found[e] = (np.concatenate([t for t, _ in parts]), np.concatenate([a[:, 0] for _, a in parts]).astype(float))
  return found


class Data(NamedTuple):
  """every series the cards read, by source, as (t, v) in log seconds, and their value names"""
  series: dict
  labels: dict
  brand: str | None
  starts: list[float]  # each segment's start
  names: list[str]
  notes: list[str]

  def get(self, source):
    return self.series.get(source)


def _brand(route) -> str | None:
  for seg in route.segments:
    try:
      platform = seg.selection.platform
    except ValueError:
      continue
    if platform:
      return platform.split("_")[0]
  return None


def _uds(route, s: Uds) -> tuple[np.ndarray, np.ndarray]:
  """the session requests to s.address, as UDS_NAMES numbers"""
  ts, vs = [], []
  for seg in route.segments:
    f = seg.frames
    sel = (f.address == s.address) & (f.src == s.src)
    for t, d in zip(f.t[sel].tolist(), f.dat[sel].tolist(), strict=True):
      b = int(d).to_bytes(8, "little")
      kind = {(0x10, 0x01): 1, (0x10, 0x02): 2}.get((b[1], b[2]), 3 if b[1] == 0x3E else None)
      if kind is not None:
        ts.append(t)
        vs.append(kind)
  return np.array(ts, float), np.array(vs, float)


def _bytes(dat: np.ndarray, i: int) -> np.ndarray:
  return ((dat >> np.uint64(8 * i)) & np.uint64(0xFF)).astype(np.int64)


def _motorola(dat: np.ndarray, start: int, length: int, signed=False) -> np.ndarray:
  """a big-endian (DBC @0) field of 8-byte payloads, as little-endian integers"""
  out = np.zeros(len(dat), np.int64)
  b = start
  for _ in range(length):
    out = (out << 1) | ((dat >> np.uint64(b)) & np.uint64(1)).astype(np.int64)
    b = b - 1 if b % 8 else b + 15
  return np.where(out >= 1 << (length - 1), out - (1 << length), out) if signed else out


def _close_object(t, address, dat):
  """the camera's close object (CAM_TSR_OBJECT, undefined in the DBC): bytes 0-2 idle at 7F 3F FF; when a car is
  close ahead while creeping or stopped all three carry one number n (byte 1; byte 0 is 0x40 + n, byte 2 4n + 3).
  What n measures is not settled, so it is the raw number; idle is NaN"""
  b0 = _bytes(dat, 0)
  return t, np.where(b0 != 0x7F, _bytes(dat, 1), np.nan).astype(float)


def _nearest_track(t, address, dat):
  """the distance of the radar's nearest track (RADAR_TRACK_361 to 364) within 20 deg and 40 m, at each of their
  frames from the others' latest; NaN when none"""
  tracks = []
  for a in np.unique(address):
    on = address == a
    d = _motorola(dat[on], 7, 12) * 0.0625
    ang = _motorola(dat[on], 11, 12, signed=True) * 0.015625
    tracks.append((t[on], np.where((d > 0.3) & (d < 40) & (np.abs(ang) < 20), d, np.inf)))
  if not tracks:
    return t[:0], np.zeros(0)
  times = np.unique(t)
  best = np.full(len(times), np.inf)
  for tt, d in tracks:
    j = np.searchsorted(tt, times, side="right") - 1
    fresh = (j >= 0) & (times - tt[np.maximum(j, 0)] < 0.2)
    best = np.where(fresh, np.minimum(best, d[np.maximum(j, 0)]), best)
  return times, np.where(np.isfinite(best), best, np.nan)


RAW = {"close_object": _close_object, "nearest_track": _nearest_track}


def _raw(route, s: Raw) -> tuple[np.ndarray, np.ndarray]:
  ts, vs = [], []
  for seg in route.segments:
    f = seg.frames
    sel = np.isin(f.address, s.addresses) & (f.src == s.src)
    t, v = RAW[s.decoder](f.t[sel], f.address[sel], f.dat[sel])
    ts.append(t)
    vs.append(v)
  return np.concatenate(ts).astype(float), np.concatenate(vs).astype(float)


def load(route) -> Data:
  from rlogscan.decode import load_dbc, value_names
  brand = _brand(route)
  rows = ROWS + BRAND_ROWS.get(brand, [])
  events = [r.source for r in rows if isinstance(r.source, Event)]
  series: dict = dict(_events(route, list(dict.fromkeys(events + STOP_EVENTS))))
  notes = [f"not in this log: {e.name}" for e in events if e not in series]
  if brand not in BRAND_ROWS:
    notes.append(f"no CAN rows for {brand or 'this car'}: openpilot's own only")
  labels: dict = {}
  tables: dict = {}
  car_state = {e: f for e, f in BRAND_MILESTONES.get(brand, {}).get("car_state", {}).items() if e not in series}
  for s in [r.source for r in rows] + [c for c, _ in car_state.values()]:
    if s in series:
      continue
    if isinstance(s, Uds):
      series[s] = _uds(route, s)
      continue
    if isinstance(s, Raw):
      series[s] = _raw(route, s)
      if not np.isfinite(series[s][1]).any():  # never there, or never off idle: no row
        del series[s]
      continue
    if not isinstance(s, (Can, Frames)):
      continue
    if s.message not in tables:
      try:
        tables[s.message] = route.msg(s.message)
      except (KeyError, ValueError) as e:
        tables[s.message] = None
        notes.append(f"{s.message}: {e.args[0] if e.args else e}")
    tab = tables[s.message]
    if tab is None:
      continue
    on = tab["src"] == s.src
    if isinstance(s, Frames):
      series[s] = (tab["t"][on], np.ones(int(on.sum())))
      continue
    if s.signal not in tab:
      notes.append(f"not in the DBC: {s.message}.{s.signal}")
      continue
    series[s] = (tab["t"][on], tab[s.signal][on].astype(float))
    for d in tab.meta.get("dbc", []):  # the value names of the DBC that decoded it
      source = d["name"] if d["file"].startswith("generated:") else d["file"]
      address = load_dbc(source).name_to_msg[tab.meta["message"]].address
      names = value_names(source).get((address, s.signal))
      if names:
        labels[s] = names
  derived = [e for e, (c, fn) in car_state.items() if c in series]
  for e in derived:
    c, fn = car_state[e]
    series[e] = (series[c][0], fn(series[c][1]).astype(float))
  if derived:
    notes = [n for n in notes if n not in {f"not in this log: {e.name}" for e in derived}]
    notes.append("no carState: " + ", ".join(e.field for e in derived) + " read from CAN as the car port does")
  return Data(series, labels, brand, [seg.start for seg in route.segments], [seg.name for seg in route.segments],
              notes)


# ***** finding and timing *****

def _at(tv, x, default=0.0):
  """the value at or before x"""
  if tv is None:
    return default
  t, v = tv
  i = np.searchsorted(t, x, side="right") - 1
  return float(v[i]) if i >= 0 else default


def _edges(tv, a, b, up=True, to=None) -> list[float]:
  """the times in (a, b] the series turns on (up) or off, or turns to the value `to`"""
  if tv is None:
    return []
  t, v = tv
  on = (v == to) if to is not None else (v > 0)
  change = np.flatnonzero(on[1:] != on[:-1]) + 1
  hits = change[on[change] == (True if to is not None else up)]
  return [float(x) for x in t[hits] if a < x <= b]


def _where(tv, a, b, cond) -> list[float]:
  """the times in (a, b] the series' value meets cond"""
  if tv is None:
    return []
  t, v = tv
  w = (t > a) & (t <= b)
  return [float(x) for x in t[w][cond(v[w])]]


def _first(xs):
  return xs[0] if xs else None


def _last(xs):
  return xs[-1] if xs else None


def find_stops(route, events=None) -> list[dict]:
  """the route's stops, from carState.standstill: t0 and t1 (when the car moved again, or the route ended) in log
  time, the segment and time in it, and what ended it"""
  ev = events if events is not None else _events(route, STOP_EVENTS)
  if STANDSTILL not in ev:
    return []
  t, still = ev[STANDSTILL]
  edges = np.diff(np.concatenate([[0], (still > 0).astype(int), [0]]))
  starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)  # ends: the first row moving again
  seg_starts = [seg.start for seg in route.segments]
  out = []
  for a, b in zip(starts, ends, strict=True):
    t0 = float(t[a])
    ended = b < len(t)
    t1 = float(t[b]) if ended else float(t[-1])
    g = int(np.searchsorted(seg_starts, t0, side="right") - 1)
    stop = {"t0": t0, "t1": t1, "segment": route.segments[g].name, "in_segment": t0 - seg_starts[g],
            "hold": t1 - t0, "long_active": _at(ev.get(LONG_ACTIVE), t0) > 0, "ended": ended}
    if not ended:
      stop["resumed_by"] = "route ended"
    elif _edges(ev.get(GAS), t1 - GAS_BEFORE_RESUME, t1) or _at(ev.get(GAS), t1) > 0:
      stop["resumed_by"] = "driver (gas)"
    elif _at(ev.get(LONG_ACTIVE), t1) > 0:
      stop["resumed_by"] = "openpilot"
    else:
      stop["resumed_by"] = "not engaged"
    moving = _first(_where(ev.get(V_EGO), t1, t1 + 10, lambda v: v > 1.0)) if ended else None
    stop["to_1_m_s"] = None if moving is None else moving - t1
    flags = []
    if _edges(ev.get(LONG_ACTIVE), t0 - 2, t1 + 5, up=False):
      flags.append("long control disengaged")
    if _where(ev.get(BRAKE), t0, t1, lambda v: v > 0):
      flags.append("driver braked")
    stop["flags"] = flags
    out.append(stop)
  return out


class Milestone(NamedTuple):
  t: float
  what: str
  who: str
  bad: bool = False  # late, missing or wrong: marked red


def describe(stop: dict, data: Data) -> dict:
  """the stop's chain: milestones in time order, the go and its wavers, who launched it, the delays, and flags"""
  g = data.get
  t0, t1, ended = stop["t0"], stop["t1"], stop["ended"]
  ms: list[Milestone] = []
  flags: list[str] = []

  def add(t, what, who, bad=False):
    if t is not None:
      ms.append(Milestone(t, what, who, bad))
    return t

  add(_last(_edges(g(SHOULD_STOP), t0 - 15, t0)), "stop asked", "planner")
  add(_last(_edges(g(LONG_STATE), t0 - 15, t0, to=2)), "long control stopping", "long control")
  add(t0, "standstill", "car")
  end_active = _first(_edges(g(LONG_ACTIVE), t0, t1, up=False))
  active_until = end_active if end_active is not None else t1
  # the go: shouldStop falling while standing and long control is on; each return to stop before that ends is a waver
  go = add(_first(_edges(g(SHOULD_STOP), t0, active_until, up=False)), "go asked", "planner")
  wavers = _edges(g(SHOULD_STOP), go, active_until) if go is not None else []
  for w in wavers:
    add(w, "stop asked again (waver)", "planner", bad=True)
  add(_first(_where(g(A_TARGET), t0, t1, lambda v: v > 0)), "target accel above 0", "planner")
  if go is not None:
    add(_first(sorted(_edges(g(LONG_STATE), go, t1 + 1, to=1) + _edges(g(LONG_STATE), go, t1 + 1, to=3))),
        "long control leaves stopping", "long control")
  accel = add(_first(_where(g(ACCEL), t0, t1 + 1, lambda v: v > 0)), "accel command above 0", "long control")
  gas = add(_first(_edges(g(GAS), t0, t1)), "gas pressed", "driver", bad=True)
  add(_first(_edges(g(BRAKE), t0, t1)), "brake pressed", "driver")
  add(end_active, "long control disengaged", "long control", bad=True)
  dropped = add(_first(_edges(g(CRUISE), t0 - 6, t1 + 3, up=False)), "cruise dropped", "cruise", bad=True)
  if dropped is not None:
    add(_first(_edges(g(CRUISE), dropped, t1 + 6)), "cruise back", "cruise")
  if ended:
    add(t1, "moving", "car")
    add(_first(_where(g(V_EGO), t1, t1 + 10, lambda v: v > 1.0)), "1 m/s", "car")

  delays = {}
  latched = pulse = releasing = None
  m = BRAND_MILESTONES.get(data.brand)
  if m:
    for who, bits in m["stop_bits"].items():
      on = add(_last(_edges(g(bits), t0 - 15, t0 + 2)), "stop bits on", who)
      if on is not None:
        add(_first(_edges(g(bits), on, t1 + 3, up=False)), "stop bits off", who)
    latched = add(_first(_edges(g(m["hold"]), t0, t1, to=m["hold_latched"])), "body latched (HOLDING)", "body")
    flicker = _edges(g(m["hold"]), t0 - 2, latched if latched is not None else t1, to=m["hold_releasing"])
    if len(flicker) > 1:
      flags.append(f"hold state flickered {len(flicker)} times before latching")
    for who, bits in m["pulse"].items():
      pulses = _edges(g(bits), go if go is not None else t0, t1 + 1)
      if pulses:
        tt, vv = g(bits)
        frames = int(((tt >= pulses[0]) & (tt <= pulses[0] + 1) & (vv > 0)).sum())
        add(pulses[0], f"unlatch pulse ({frames} frames)", who)
        pulse = pulses[0] if pulse is None else min(pulse, pulses[0])  # the first, from either sender
      if len(pulses) > 1:
        flags.append(f"{len(pulses)} unlatch pulses from the {who}")
    if latched is not None:
      releasing = add(_first(_edges(g(m["hold"]), latched, t1 + 1, to=m["hold_releasing"])), "body releasing", "body")
      if releasing is not None:
        add(_first(_edges(g(m["hold"]), releasing, t1 + 2, to=m["hold_idle"])), "body idle", "body")
      if pulse is None and ended:
        add(releasing if releasing is not None else t1, "no unlatch pulse sent", "either sender", bad=True)
        flags.append("no unlatch pulse")
    uds = g(m["uds"])
    silenced = _first(_where(uds, t0 - 15, t1, lambda v: v == 2))
    if silenced is not None:
      add(silenced, "radar silenced (UDS 10 02)", "openpilot")
      released = add(_first(_where(uds, silenced, t1 + 5, lambda v: v == 1)), "radar released (UDS 10 01)",
                     "openpilot")
      if released is not None:
        back = add(_first(_where(g(m["radar"]), released, released + 5, lambda v: v > 0)), "radar back", "radar")
        if back is None:
          add(released, "radar not back", "radar", bad=True)
        again = _first(_where(uds, released, released + SILENCED_AGAIN, lambda v: v == 2))
        if again is not None:
          add(again, "radar silenced again", "openpilot", bad=True)
          flags.append(f"radar silenced again {again - released:.2f} s after its release")
    err = g(m["radar_error"])
    if err is not None:
      tt, vv = err
      normal = int(np.bincount(vv.astype(int)).argmax())  # the route's usual status
      w = (tt >= t0 - 6) & (tt <= t1 + 3)
      x = vv[w].astype(int)
      first = x[:1] != normal  # already off normal as the window opens: the radar came back with it
      changed = np.flatnonzero(np.concatenate([first, x[1:] != x[:-1]]))
      for i in changed:
        off = bool(x[i] != normal)
        add(float(tt[w][i]), f"radar error status {x[i]}" if off else "radar error cleared", "radar", bad=off)
      if len(changed):
        seq = [normal] + x[changed].tolist()  # from the usual status, whatever the window opened on
        flags.append(f"radar error status {' → '.join(map(str, seq))}")
    for who in m["stop_bits"]:
      if g(m["stop_bits"][who]) is None or g(m["pulse"][who]) is None:
        continue
      tt, vv = g(m["pulse"][who])
      w = (tt >= t0 - 6) & (tt <= t1 + 3) & (vv > 0)
      if w.any() and (np.array([_at(g(m["stop_bits"][who]), x) for x in tt[w]]) > 0).any():
        flags.append(f"stop bits and unlatch pulse in the same frame from the {who}")
    delays["standstill → body latched"] = None if latched is None else latched - t0
    delays["go → pulse"] = None if go is None or pulse is None else pulse - go
    delays["go → body releasing"] = None if go is None or releasing is None else releasing - go

  delays["go → accel > 0"] = None if go is None or accel is None else accel - go
  delays["go → moving"] = t1 - go if ended and go is not None else None
  # from the go, the gas, the body releasing or the car moving on, the car may be launched: up to, not at, the first
  held_until = min(x for x in (go, gas, end_active, releasing, t1) if x is not None)
  if _where(g(V_EGO), (latched if latched is not None else t0) + 0.5, held_until - 1e-6, lambda v: v > 0.1):
    flags.append("creep: moving while held")
  if wavers:
    flags.append(f"go wavered {len(wavers)} time{'s' * (len(wavers) != 1)}")
  if gas is not None and ended:
    flags.append("driver's gas needed")
  if dropped is not None:
    flags.append("cruise dropped")

  if not ended:
    launched = "the route ending"
  elif gas is not None:
    launched = "the driver's gas"
  elif _at(g(LONG_ACTIVE), t1) > 0:
    launched = "openpilot"
  elif g(LONG_ACTIVE) is None and m and _at(g(m["cruise"]), t1) > 0:
    launched = "stock cruise"
  else:
    launched = "the driver (not engaged)"
  ms.sort(key=lambda x: x.t)
  return {"milestones": ms, "go": go, "wavers": len(wavers), "launched_by": launched, "gas": gas,
          "latched": latched, "delays": delays, "flags": flags}


def position(data: Data, t: float) -> str:
  """where t is, as it's quoted: <segment> +s (route s)"""
  g = max(int(np.searchsorted(data.starts, t, side="right") - 1), 0)
  return f"{data.names[g]} +{t - data.starts[g]:.2f} s (route {t - data.starts[0]:.2f} s)"


def _number(data: Data, g: int) -> int:
  """segment g's number, as its name gives it (<route>--<n>, dongle/route/<n>); its place in the route if none"""
  n = segment_key(data.names[g])[1]
  return n if n >= 0 else g


def where(data: Data, t: float) -> str:
  """t as a position to quote and find: seg N +s (route s), s from the segment's start as Segment.start has it, the
  route's from its first segment's"""
  g = max(int(np.searchsorted(data.starts, t, side="right") - 1), 0)
  return f"seg {_number(data, g)} +{t - data.starts[g]:.2f} ({t - data.starts[0]:.2f} s)"


def sentence(k: int, stop: dict, card: dict, data: Data) -> str:
  t0 = stop["t0"]
  parts = [f"Stop {k}", position(data, t0), f"stood {stop['hold']:.1f} s"]
  if card["latched"] is not None:
    parts.append(f"body held from +{card['latched'] - t0:.1f} s")
  go = card["go"]
  if go is not None:
    parts.append(f"go asked by the planner at +{go - t0:.2f} s"
                 + (f", wavered {card['wavers']} time{'s' * (card['wavers'] != 1)}" if card["wavers"] else ""))
  elif stop["ended"] and data.get(SHOULD_STOP) is not None:  # a log without the planner says nothing of it
    parts.append("the planner never asked to go")
  launched = f"launched by {card['launched_by']}"
  if card["launched_by"] == "the driver's gas" and go is not None:
    launched += f" {card['gas'] - go:.2f} s after the go"
  elif card["launched_by"] == "openpilot" and go is not None:
    launched += f", moving {stop['t1'] - go:.2f} s after the go"
  parts.append(launched)
  return " · ".join(parts)


# ***** the page *****

def _numbers(a) -> list:
  """floats, NaN as null"""
  a = np.asarray(a, np.float64)
  out = np.round(a, 6).tolist()
  for i in np.flatnonzero(np.isnan(a)).tolist():
    out[i] = None
  return out


def _hold(t: np.ndarray) -> float | None:
  """how long a frame's value is drawn held: 5 of the series' mean intervals; past it, a gap"""
  if len(t) < 2 or t[-1] <= t[0]:
    return None
  return 5 * float(t[-1] - t[0]) / (len(t) - 1)


def _values(v: np.ndarray, labels: dict | None = None) -> list:
  """a state's values other than 0, in order, each its own colour: its value table's, the same on every page, or
  else the route's, the same on every card; none past the 8 colours there are"""
  v = np.asarray(v, np.float64)
  if labels:
    values = np.array(sorted(k for k in labels if k != 0), np.float64)
  else:
    values = np.unique(v[~np.isnan(v) & (v != 0)])
  return _numbers(values) if len(values) <= 8 else []


def _chart(name: str, anchor_name: str, anchor: float, a: float, b: float, data: Data, card: dict, t0: float) -> dict:
  """a chart of the rows from anchor + a to anchor + b, times from the anchor, the milestones in it marked; offset
  is the anchor's time from the stop's standstill t0"""
  groups = []
  for group in GROUPS:
    rows = []
    for r in ROWS + BRAND_ROWS.get(data.brand, []):
      if r.group != group or data.get(r.source) is None:
        continue
      t, v = data.get(r.source)
      i0 = max(int(np.searchsorted(t, anchor + a, side="right")) - 1, 0)  # the frame held into the window too
      i1 = int(np.searchsorted(t, anchor + b, side="right"))
      labels = r.labels or data.labels.get(r.source) or {}
      rows.append({"label": r.label, "raw": r.source.name, "kind": r.kind, "t": _numbers(t[i0:i1] - anchor),
                   "v": _numbers(v[i0:i1]), "hold": _hold(t), "labels": {str(k): n for k, n in labels.items()},
                   "values": _values(v, labels) if r.kind == "state" else [], "zero": r.zero})
    if rows:
      groups.append({"group": group, "rows": rows})
  marks = [{"n": n, "t": m.t - anchor, "label": m.what, "bad": m.bad} for n, m in enumerate(card["milestones"], 1)
           if anchor + a <= m.t <= anchor + b]  # numbered as in the card's table
  return {"name": name, "anchor": anchor_name, "offset": anchor - t0, "a": a, "b": b, "marks": marks,
          "groups": groups}


def _seconds(x):
  return "-" if x is None else f"{x:.2f} s"


def view(route, title: str | None = None, after: float = AFTER_GO) -> tuple[str, list[dict]]:
  """the stopgo page of a route, and its cards (each stop with its describe()): each launch charted to `after`
  seconds past the go, or to the next stop's standstill when that comes sooner"""
  from rlogscan.cards import page
  data = load(route)
  stops = find_stops(route, data.series)
  cards, rows = [], []
  delay_names = ["standstill → body latched", "go → accel > 0", "go → pulse", "go → body releasing", "go → moving"]
  for k, stop in enumerate(stops, 1):
    card = describe(stop, data)
    t0, t1 = stop["t0"], stop["t1"]
    prev, milestones = None, []
    for m in card["milestones"]:
      milestones.append({"t": m.t - t0, "dt": None if prev is None else m.t - prev, "what": m.what, "who": m.who,
                         "bad": m.bad})
      prev = m.t
    until = stops[k]["t0"] if k < len(stops) else np.inf  # the next stop's standstill: its own card from there
    launch = next(((t, n) for t, n in ((card["go"], "the go"), (card["gas"], "the gas"), (t1, "moving"))
                   if t is not None), (t1, "moving"))
    if stop["ended"] and stop["hold"] < SHORT_STOP:
      end = min(launch[0] + after, until)
      charts = [_chart("Stop and launch", "standstill", t0, STOP_WINDOW[0], max(end, t1) - t0, data, card, t0)]
    else:
      charts = [_chart("Stop", "standstill", t0, *STOP_WINDOW, data, card, t0)]
      if stop["ended"]:
        end = min(after, until - launch[0])
        charts.append(_chart("Launch", launch[1], launch[0], -LAUNCH_BEFORE, max(end, 0.5), data, card, t0))
    places = f"standstill {where(data, t0)}" + (f" · {launch[1].removeprefix('the ')} {where(data, launch[0])}"
                                                 if stop["ended"] else "")
    cards.append({"sentence": sentence(k, stop, card, data), "position": position(data, t0), "where": places,
                  "t0": t0 - data.starts[0], "flags": card["flags"], "milestones": milestones, "charts": charts,
                  "stop": stop, "describe": card})
    delays = card["delays"]
    cells = [where(data, t0), f"{stop['hold']:.1f} s", card["launched_by"],
             str(card["wavers"]), *[_seconds(delays.get(d)) for d in delay_names], "; ".join(card["flags"]) or "-"]
    pulse_missing = "no unlatch pulse" in card["flags"]
    bad = [False, False, card["launched_by"] != "openpilot", card["wavers"] > 0,
           False, False, pulse_missing, False, False, bool(card["flags"])]
    rows.append({"cells": cells, "bad": bad})
  summary = {"columns": ["stop", "stood", "launched by", "wavers", *delay_names, "flags"], "rows": rows}
  name = data.names[0].rsplit("--", 1)[0] if data.names else ""
  page_cards = [{k: v for k, v in c.items() if k not in ("stop", "describe")} for c in cards]
  segments = [{"n": _number(data, g), "t": start - data.starts[0]} for g, start in enumerate(data.starts)]
  return page(title or f"stop and go: {name}", summary, page_cards, data.notes, segments), cards
