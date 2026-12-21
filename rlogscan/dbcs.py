"""Which DBCs decode which bus of a log, and the record of where each came from.

  sel = select(log)                                       # from the log's carParams, as the car's port reads them
  sel = select(log, dbc={"pt": "path/to/findings.dbc"})   # one role overridden, the others still from carParams
  sel = select(log, dbc={0: ["mazda_2017", "mazda_radar"], 2: "my_cam.dbc"})   # by bus: nothing from the port
  sel.for_src(128)                                        # the DBCs for a src: its bus's, for an echo the echoed one's

From carParams: carFingerprint (old names migrated, as opendbc does) names the platform, whose DBC by role
(opendbc.car.<brand>.values) and buses come from the port's own parser setup: its CarState.get_can_parsers and its
RadarInterface, given a CarParams with the log's openpilotLongitudinalControl, and the log's flags on top of the
platform's own (see port_buses). The radar is asked for even
when the log's car has it unavailable, so its frames still decode. Several DBCs on one bus are kept apart, never
merged: a frame is decoded once per DBC that defines it.

Every DBC is recorded as a Source: the name or path given, the file, the sha256 of its text, and why it was chosen.
"""
import hashlib
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from rlogscan import env
from rlogscan.decode import dbc_text, inline_dbc, is_inline
from rlogscan.reader import Log


@dataclass(frozen=True)
class Source:
  name: str     # an opendbc DBC name, or the .dbc path as given
  file: str     # the .dbc read, or "generated:<name>" for one opendbc generates
  sha256: str   # of the DBC text
  why: str      # "carParams MAZDA_CX5_2022 pt", "override pt", "override bus 0"


@dataclass
class Selection:
  buses: dict[int, list[Source]]
  fingerprint: str | None = None  # carFingerprint as logged
  platform: str | None = None     # the platform it migrates to
  flags: int | None = None        # the CarParams flags the port was asked with
  car_params_from: str | None = None  # the segment whose carParams were used, when not the log's own
  opendbc_commit: str | None = field(default_factory=env.opendbc_commit)

  def for_src(self, src: int) -> list[Source]:
    """a src's DBCs: its bus's, and for openpilot's sent (128 + bus) and rejected (192 + bus) echoes also the echoed
    bus's (a port may read an echo src itself, as GM's loopback parser does src 128)"""
    out = list(self.buses.get(src, []))
    if src >= 128:
      out += [s for s in self.buses.get(src - (192 if src >= 192 else 128), []) if s not in out]
    return out


def source(name: str, why: str) -> Source:
  """the DBC's provenance: name an opendbc DBC (generated ones included), a .dbc path, or an inline: reference (named
  inline_<sha256 prefix>)"""
  short, file, text = dbc_text(name)
  return Source(short if file.startswith("inline:") else name, file, hashlib.sha256(text).hexdigest(), why)


@cache
def port_buses(platform: str, log_flags: int = 0,
               openpilot_longitudinal: bool = False) -> tuple[tuple[tuple[str, str, int], ...], int]:
  """(role, dbc name, bus) of every parser the platform's port sets up, and the CarParams flags it was given: the
  platform's own (this opendbc's) with the log's on top, since an older log may lack ones added since (a RAV4 TSS2
  CCS segment logs only HYBRID, not TSS2). role is the DBC's role in the platform's DBC dict (pt for the pt DBC also
  on the camera bus), else the parser's own. Cached: the answer depends only on the arguments and the imported code"""
  env.use_openpilot()
  from opendbc.car import Bus
  from opendbc.car.car_helpers import interfaces
  from opendbc.car.values import PLATFORMS
  CI = interfaces[platform]
  CP = CI.get_non_essential_params(platform)
  CP.flags = flags = CP.flags | log_flags
  CP.openpilotLongitudinalControl = openpilot_longitudinal
  CP.radarUnavailable = False
  dbc_dict = PLATFORMS[platform].config.dbc_dict
  role_of = {name: str(role) for role, name in reversed(list(dbc_dict.items()))}
  parsers = [(str(role), p) for role, p in CI.CarState(CP).get_can_parsers(CP).items()]
  if Bus.radar in dbc_dict and (rcp := getattr(CI.RadarInterface(CP), "rcp", None)) is not None:
    parsers.append((str(Bus.radar), rcp))
  out = []
  for role, p in parsers:
    entry = (role_of.get(p.dbc_name, role), p.dbc_name, p.bus)
    if entry not in out:
      out.append(entry)
  return tuple(out), flags


def _names(v) -> list[str]:
  """an override's DBCs, one or a list: names, paths, or DBCs given inline (a dict or DBC text), held as their inline:
  reference"""
  given = [v] if isinstance(v, (str, Path, dict)) else list(v)
  return [inline_dbc(x) if is_inline(x) else str(x) for x in given]


def car_params(log: Log) -> tuple[str, int, bool] | None:
  """what selection reads of the log's (last) carParams: carFingerprint, flags, openpilotLongitudinalControl"""
  _, fingerprints = log.text("carParams", "carFingerprint")
  if not fingerprints:
    return None
  _, cp = log.get("carParams", ["flags", "openpilotLongitudinalControl"])
  return fingerprints[-1], int(cp[-1, 0]), bool(cp[-1, 1])


def select(log: Log, dbc: dict | None = None, fallback=None) -> Selection:
  """fallback() gives (car_params, the segment they are from) for a log without carParams, as a route's segments
  lend each other theirs: a drive's last, short segment may end before its first carParams"""
  if isinstance(dbc, (str, Path)):
    raise TypeError(f"dbc={dbc!r} names no role or bus: use {{'pt': {str(dbc)!r}}} or {{0: {str(dbc)!r}}}")
  dbc = dict(dbc or {})
  if dbc and all(isinstance(k, int) for k in dbc):
    return Selection({bus: [source(n, f"override bus {bus}") for n in _names(v)] for bus, v in sorted(dbc.items())})
  if not all(isinstance(k, str) for k in dbc):
    raise TypeError(f"dbc keys are all roles (str) or all buses (int), not both: {list(dbc)}")

  car, car_from = car_params(log), None
  if car is None and fallback is not None and (lent := fallback()) is not None:
    car, car_from = lent
  if car is None:
    raise ValueError("no carParams in the log: override the DBCs by bus (--dbc 0=mazda_2017, or dbc={0: [...]})")
  fingerprint, log_flags, openpilot_longitudinal = car
  env.use_openpilot()
  from opendbc.car.fingerprints import MIGRATION
  platform = MIGRATION.get(fingerprint, fingerprint)
  parsers, flags = port_buses(platform, log_flags, openpilot_longitudinal)
  unknown = set(dbc) - {role for role, _, _ in parsers}
  if unknown:
    raise ValueError(f"no role {sorted(unknown)} for {platform}: its roles are {sorted({r for r, _, _ in parsers})}")

  buses: dict[int, list[Source]] = {}
  for role, name, bus in parsers:
    if role in dbc:
      new = [source(n, f"override {role}") for n in _names(dbc[role])]
    else:
      new = [source(name, f"carParams {platform} {role}" + (f" (of {car_from})" if car_from else ""))]
    buses.setdefault(bus, []).extend(s for s in new if s not in buses[bus])
  return Selection(dict(sorted(buses.items())), fingerprint, platform, flags, car_params_from=car_from)
