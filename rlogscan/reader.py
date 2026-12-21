"""rlogs through the Cap'n Proto C++ library (csrc/rlog_capnp.cc): fields by name from cereal's compiled-in schema,
every pointer checked by capnp. No pycapnp.

  log = Log(path)                                         # an rlog.zst, or Log(raw=bytes) for unpacked bytes
  t0, t1, n = log.span()                                  # first and last event time, number of events
  t, a = log.get("carState", ["vEgo", "steeringAngleDeg", "gasPressed"])
  t, a = log.get("carControl", ["torque"], path=["actuators"])
  t, a = log.get("modelV2", [("y", 0), ("y", 10)], path=[("laneLines", 1)])
  t, a = log.get("modelV2", [("laneLineProbs", 1)])
  t, a = log.get("onroadEvents", ["name"], path=[ALL])   # one row per event, NaN for none
  t, s = log.text("carParams", "carFingerprint")         # a Text field: str, None where the path isn't there
  t, addr, src, dat, length = log.can()                   # every frame, dat = first 8 bytes as a little-endian uint64
  picked(raw, [(0, 0x21B)])                               # only these (src, address), 8-byte frames

t is seconds of logMonoTime, a is float64 [rows, fields]. A field is a name (a number, bool or enum) or (name, i) for
element i of a list of numbers, (name, "len") for its length. A path step is a struct field's name, (name, i) for
element i of a List(struct) field, or ALL as the only step for an event that is itself a list.
Build: rlogscan build (rlogscan/build.py)
"""
import ctypes as ct
import warnings
from pathlib import Path
from typing import NamedTuple

import numpy as np

from rlogscan import env

LIB = Path(__file__).resolve().parent / "_rlog_capnp.so"
ABI = 5  # csrc/rlog_capnp.cc's rlog_abi()
ALL = "all"

if not LIB.exists():
  raise ImportError(f"{LIB} is not built: run rlogscan build")
native = ct.CDLL(str(LIB))
if not hasattr(native, "rlog_abi") or native.rlog_abi() != ABI:
  raise ImportError(f"{LIB} is from an older rlogscan: run rlogscan build")
native.rlog_cereal_hash.argtypes = []
native.rlog_cereal_hash.restype = ct.c_char_p
native.rlog_span.argtypes = [ct.c_char_p, ct.c_size_t] + [ct.c_void_p] * 3
native.rlog_span.restype = ct.c_char_p
native.rlog_can.argtypes = [ct.c_char_p, ct.c_size_t, ct.c_int, ct.c_size_t] + [ct.c_void_p] * 6
native.rlog_can.restype = ct.c_char_p
native.rlog_picked.argtypes = [ct.c_char_p, ct.c_size_t, ct.c_size_t, ct.c_void_p, ct.c_size_t] + [ct.c_void_p] * 5
native.rlog_picked.restype = ct.c_char_p
native.rlog_fields.argtypes = [ct.c_char_p, ct.c_size_t, ct.c_char_p, ct.c_char_p, ct.c_char_p, ct.c_size_t,
                               ct.c_void_p, ct.c_void_p, ct.c_void_p]
native.rlog_fields.restype = ct.c_char_p
native.rlog_text.argtypes = [ct.c_char_p, ct.c_size_t, ct.c_char_p, ct.c_char_p, ct.c_char_p, ct.c_size_t,
                             ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.c_size_t, ct.c_void_p]
native.rlog_text.restype = ct.c_char_p
native.rlog_fast.argtypes = [ct.c_int]
native.rlog_fast.restype = ct.c_int



def _built(name: str, restype, default):
  """a fact the build compiled in, or default for a reader built before it was"""
  if not hasattr(native, name):
    return default
  fn = getattr(native, name)
  fn.argtypes, fn.restype = [], restype
  v = fn()
  return v.decode() if isinstance(v, bytes) else v


BUILT_CEREAL_HASH = native.rlog_cereal_hash().decode()
BUILT_SOURCE_HASH = _built("rlog_source_hash", ct.c_char_p, "unknown")
BUILT_FROM = _built("rlog_built_from", ct.c_char_p, "unknown")  # the openpilot it was built against, git describe's
SHIPPED = bool(_built("rlog_shipped", ct.c_int, 0))  # the reader a wheel ships, built against an openpilot release


def read_words(on: bool) -> bool:
  """whether can, picked and get read simple events straight from their words (the default), or every event through
  a capnp reader, the reference they are tested against; the previous setting"""
  return bool(native.rlog_fast(int(on)))


def cereal_differs() -> str | None:
  """how the checkout's cereal differs from the reader's, or None when it doesn't or there's no checkout to compare"""
  try:
    now = env.cereal_hash()
  except (RuntimeError, OSError):
    return None
  if now != BUILT_CEREAL_HASH:
    return f"cereal changed since the reader was built ({BUILT_CEREAL_HASH[:12]} -> {now[:12]})"
  return None


def stale() -> list[str]:
  """why the build is out of date: its source changed since, or the checkout's cereal did for a reader built from
  that checkout. A shipped reader reads logs of any openpilot: a newer cereal only adds fields it can't name"""
  why = []
  source = env.reader_source_hash()
  if source != BUILT_SOURCE_HASH:
    why.append(f"the reader's source (csrc/) changed since it was built ({BUILT_SOURCE_HASH[:12]} -> {source[:12]})")
  if not SHIPPED and (differs := cereal_differs()):
    why.append(differs)
  return why


if _why := stale():
  warnings.warn("; ".join(_why) + ": run rlogscan build", stacklevel=2)


def decompress(path) -> bytes:
  """streaming: device-written rlogs have no content size in the zstd frame header"""
  import zstandard
  with open(path, "rb") as f, zstandard.ZstdDecompressor().stream_reader(f) as r:
    return r.read()


class Log:
  """one rlog, decompressed into memory once (path, an rlog.zst or rlog), or raw bytes already decompressed"""

  def __init__(self, path=None, raw=None):
    self.raw = raw if raw is not None else decompress(path)

  def span(self) -> tuple[float, float, int]:
    """the first and last event's time (seconds of logMonoTime) and the number of events"""
    first, last, count = ct.c_uint64(), ct.c_uint64(), ct.c_size_t()
    err = native.rlog_span(self.raw, len(self.raw), ct.byref(first), ct.byref(last), ct.byref(count))
    if err:
      raise ValueError(err.decode())
    return first.value / 1e9, last.value / 1e9, count.value

  def _rows(self, path, rows_per_event):
    """the path as the native side spells it, and a row capacity enough for it"""
    if list(path) == [ALL]:
      return "*", len(self.raw) // 16
    path_s = "/".join(s if isinstance(s, str) else f"{s[0]}[{s[1]}]" for s in path)
    return path_s, len(self.raw) // 24 * rows_per_event

  def get(self, event, fields, path=(), rows_per_event=1):
    """an event's fields: (t, a), t in seconds of logMonoTime, a float64 [rows, fields], NaN where a field isn't
    there. A field is a name, (name, i) for element i of a list of numbers, or (name, "len"). path leads down struct
    fields, (name, i) into a List(struct), or [ALL] for a row per element of an event that is a list.
    rows_per_event bounds the rows an event can give"""
    path_s, capacity = self._rows(path, rows_per_event)
    fields_s = ",".join(f if isinstance(f, str) else f"{f[0]}[{f[1]}]" for f in fields)
    times = np.empty(capacity, np.uint64)
    out = np.empty((capacity, len(fields)), np.float64)
    used = ct.c_size_t()
    err = native.rlog_fields(self.raw, len(self.raw), event.encode(), path_s.encode(), fields_s.encode(), capacity,
                             times.ctypes.data, out.ctypes.data, ct.byref(used))
    if err:
      raise ValueError(err.decode())
    n = used.value
    return times[:n] / 1e9, out[:n].copy()

  def text(self, event, field, path=(), rows_per_event=1) -> tuple[np.ndarray, list[str | None]]:
    """a Text field, rows as get(): t and the texts, None where the path isn't there"""
    path_s, capacity = self._rows(path, rows_per_event)
    times = np.empty(capacity, np.uint64)
    present = np.empty(capacity, np.uint8)
    offsets = np.empty(capacity + 1, np.uintp)
    text = np.empty(len(self.raw), np.uint8)  # every text is inside the log, so they fit; not zeroed, not copied
    used = ct.c_size_t()
    err = native.rlog_text(self.raw, len(self.raw), event.encode(), path_s.encode(), field.encode(), capacity,
                           times.ctypes.data, present.ctypes.data, offsets.ctypes.data, text.ctypes.data, len(self.raw),
                           ct.byref(used))
    if err:
      raise ValueError(err.decode())
    n = used.value
    texts = [text[offsets[i]:offsets[i + 1]].tobytes().decode() if present[i] else None for i in range(n)]
    return times[:n] / 1e9, texts

  def can(self, event="can") -> "Frames":
    """every frame of can or sendcan"""
    capacity = len(self.raw) // 16
    times = np.empty(capacity, np.uint64)
    addr = np.empty(capacity, np.uint32)
    src = np.empty(capacity, np.uint8)
    dat = np.empty(capacity, np.uint64)
    length = np.empty(capacity, np.uint8)
    used = ct.c_size_t()
    err = native.rlog_can(self.raw, len(self.raw), int(event == "sendcan"), capacity, times.ctypes.data,
                          addr.ctypes.data, src.ctypes.data, dat.ctypes.data, length.ctypes.data, ct.byref(used))
    if err:
      raise ValueError(err.decode())
    n = used.value
    return Frames(times[:n] / 1e9, addr[:n], src[:n], dat[:n], length[:n])


class Frames(NamedTuple):
  """CAN frames, one row each"""
  t: np.ndarray        # seconds of logMonoTime
  address: np.ndarray  # uint32
  src: np.ndarray      # uint8: the bus; 128 + bus sent by openpilot, 192 + bus rejected by safety
  dat: np.ndarray      # uint64: the first 8 data bytes, little-endian (byte 0 lowest), zero-padded
  length: np.ndarray   # uint8: the data length in bytes (255 for 255 and more)


def picked(raw, want):
  """times (ns), keys (src * 2048 + address) and payloads of 8-byte frames of `want` [(src, address)], and the
  first CAN batch time"""
  capacity = len(raw) // 16
  keys_in = (ct.c_uint32 * len(want))(*[s * 2048 + a for s, a in want])
  times, vals = np.empty(capacity, np.uint64), np.empty(capacity, np.uint64)
  keys = np.empty(capacity, np.uint32)
  span, used = (ct.c_uint64 * 2)(), ct.c_size_t()
  err = native.rlog_picked(raw, len(raw), capacity, keys_in, len(want), times.ctypes.data, vals.ctypes.data,
                           keys.ctypes.data, span, ct.byref(used))
  if err:
    raise ValueError(err.decode())
  n = used.value
  return times[:n], keys[:n], vals[:n], span[0]
