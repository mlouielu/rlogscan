"""CAN frames decoded through a DBC, with opendbc's own parser (opendbc.can.dbc) and its bit semantics, in numpy: every
frame of a message at once.

  dbc = load_dbc("mazda_2017")                    # an opendbc DBC name, or a path to a .dbc file
  cols = decode(log.can(), dbc, "CRZ_INFO", src=0)
  cols["t"], cols["ACC_ACTIVE"], cols["counter_ok"]

decode returns {"t": seconds, <signal>: float64 per signal in DBC order, ...} plus, when the message has them,
"checksum_ok" (each checksum signal equals opendbc's registered checksum function) and "counter_ok" (the counter is
the previous frame's plus one, wrapping; True for the first frame). Both are computed even for DBCs whose CANParser
ignores them. A checksum is not ok when its function cannot run on the frame (too short), or the frame is longer than
the 8 bytes the reader keeps. A signal reaching past byte 8 is NaN in frames longer than 8 bytes (CAN FD), for the
same reason; in shorter ones the missing bytes read as zeros, as in opendbc.

load_dbc warns (DBCLayoutWarning) once per DBC with signals running past their message's declared size, which opendbc
accepts silently and reads as zeros: likely DBC bugs (layout_problems lists them).
"""
import warnings

import numpy as np

from rlogscan import env
from rlogscan.reader import Frames


def _dbc_module():
  env.use_openpilot()
  from opendbc.can import dbc
  return dbc


class DBCLayoutWarning(UserWarning):
  """a DBC whose signals don't fit their messages"""


def layout_problems(dbc) -> list[str]:
  """signals whose bits run past their message's declared size; opendbc reads the missing bits as zeros"""
  problems = []
  for msg in dbc.msgs.values():
    if msg.name == "VECTOR__INDEPENDENT_SIG_MSG":  # Vector's 0-byte holder of signals in no message, never sent
      continue
    for sig in msg.sigs.values():
      last = max(sig.msb, sig.lsb) // 8  # the highest byte: msb's for Intel, lsb's for Motorola
      if last >= msg.size:
        problems.append(f"{msg.name}.{sig.name} reaches byte {last} of the {msg.size}-byte message")
  return problems


def load_dbc(name_or_path: str):
  """opendbc's DBC (cached by opendbc), for a name in opendbc (generated ones included) or a .dbc path. Warns
  (DBCLayoutWarning) when signals don't fit their messages, once per DBC"""
  dbc = _dbc_module().DBC(str(name_or_path))
  if dbc.name not in _checked:
    _checked.add(dbc.name)
    if problems := layout_problems(dbc):
      warnings.warn(f"DBC {dbc.name}: {'; '.join(problems)}", DBCLayoutWarning, stacklevel=2)
  return dbc


_checked: set[str] = set()


def find_message(dbc, message: str | int):
  msg = dbc.addr_to_msg.get(message) if isinstance(message, int) else dbc.name_to_msg.get(message)
  if msg is None:
    raise KeyError(f"no message {message!r} in DBC {dbc.name}")
  return msg


def raw_values(sig, dat: np.ndarray, length: np.ndarray) -> np.ndarray:
  """the signal's integer values, sign-extended, as opendbc's Signal.get_raw_value: 0 when the frame ends before the
  signal's most significant byte, missing bytes after it read as zeros"""
  short = length < 8
  if short.any():
    keep = (np.uint64(1) << (np.minimum(length, 7).astype(np.uint64) * np.uint64(8))) - np.uint64(1)
    dat = np.where(short, dat & keep, dat)
  if sig.is_little_endian:
    # past byte 7 only when the most significant byte is, and then 0 below (frames of 8 bytes or less)
    raw = (dat >> np.uint64(min(sig.lsb, 63))) & np.uint64((1 << sig.size) - 1)
  else:
    # Motorola: with the bytes reversed (byte 0 highest), the signal's bits are contiguous, from bit `top` down to
    # `low`; below 0 are the bytes past byte 7, zeros in a frame of 8 bytes or less
    word = dat.byteswap()
    top = (7 - sig.msb // 8) * 8 + sig.msb % 8
    low = top - sig.size + 1
    if low >= 0:
      raw = (word >> np.uint64(low)) & np.uint64((1 << sig.size) - 1)
    else:
      raw = (word & np.uint64((1 << (top + 1)) - 1)) << np.uint64(-low)
  raw = np.where(length > sig.msb // 8, raw, np.uint64(0))
  if sig.is_signed:
    up = np.uint64(64 - sig.size)
    return (raw << up).view(np.int64) >> np.int64(64 - sig.size)
  return raw


def _beyond_8_bytes(sig) -> bool:
  return max(sig.msb, sig.lsb) >= 64


def _checksum_ok(sig, address, raw: int, data: bytearray) -> bool:
  try:
    return raw == sig.calc_checksum(address, sig, data)
  except IndexError:  # a frame too short for the checksum function
    return False


def decode(frames: Frames, dbc, message: str | int, src: int) -> dict[str, np.ndarray]:
  msg = find_message(dbc, message)
  sel = (frames.src == src) & (frames.address == msg.address)
  dat, length = frames.dat[sel], frames.length[sel]
  out: dict[str, np.ndarray] = {"t": frames.t[sel]}
  raws = {}
  for sig in msg.sigs.values():
    raws[sig.name] = raw = raw_values(sig, dat, length)
    value = raw.astype(np.float64) * sig.factor + sig.offset
    if _beyond_8_bytes(sig):
      value[length > 8] = np.nan  # bytes the reader doesn't keep
    out[sig.name] = value

  checksums = [s for s in msg.sigs.values() if s.calc_checksum is not None]
  if checksums:
    ok = np.ones(len(dat), bool)
    for i, (d, n) in enumerate(zip(dat.tolist(), length.tolist(), strict=True)):
      data = bytearray(d.to_bytes(8, "little")[:n])
      ok[i] = n <= 8 and all(_checksum_ok(s, msg.address, int(raws[s.name][i]), data) for s in checksums)
    out["checksum_ok"] = ok

  counters = [s for s in msg.sigs.values() if s.type == _dbc_module().SignalType.COUNTER]
  if counters:
    counter = sum(raws[s.name].astype(np.int64) << s.counter_shift for s in counters)
    ok = np.ones(len(dat), bool)
    ok[1:] = counter[1:] == (counter[:-1] + 1) % (counters[-1].max_counter + 1)
    out["counter_ok"] = ok
  return out
