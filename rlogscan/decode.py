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

load_dbc parses a DBC again whenever its text changes, so an edit is never served stale, and warns
(DBCLayoutWarning) with signals running past their message's declared size, which opendbc accepts silently and reads
as zeros: likely DBC bugs (layout_problems lists them). The warning comes once per text a process loads, however many
threads load it; RLOGSCAN_QUIET=1 (the CLI's --quiet), or a warnings filter on DBCLayoutWarning, silences it.
"""
import hashlib
import os
import re
import threading
import warnings
from pathlib import Path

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


_inline: dict[str, bytes] = {}  # DBCs given as text or a dict, by their reference, "inline:<sha256 of the text>"


def inline_dbc(dbc) -> str:
  """a DBC given as text, or as a dict of messages, held in memory: the reference, "inline:<sha256>", that load_dbc
  and the dbc= overrides of Route, select and CarSegments take as they take a name or a path. The dict is
  {message: {"address": int, "signals": {signal: "START|SIZE@ORDER+ [(FACTOR,OFFSET)]"}, "size": bytes (8),
  "values": {signal: {value: name}}}}, signals in DBC notation as --bits takes them. ValueError when it isn't one"""
  text = (_dict_dbc(dbc) if isinstance(dbc, dict) else str(dbc)).encode()
  ref = f"inline:{hashlib.sha256(text).hexdigest()}"
  _inline[ref] = text
  return ref


def is_inline(dbc) -> bool:
  """whether a dbc= value is a DBC itself, a dict or its text, rather than a name or a path"""
  return isinstance(dbc, dict) or (isinstance(dbc, str) and "BO_ " in dbc)


def _dict_dbc(messages: dict) -> str:
  """a dict of messages (inline_dbc) as DBC text"""
  lines = []
  for msg, d in messages.items():
    if not re.fullmatch(r"\w+", str(msg)) or not isinstance(d, dict) or not isinstance(d.get("address"), int):
      raise ValueError(f"{msg!r}: a message is NAME: {{'address': int, 'signals': {{...}}}}")
    lines.append(f"BO_ {d['address']} {msg}: {int(d.get('size', 8))} XXX")
    signals = d.get("signals") or {}
    if not signals:
      raise ValueError(f"{msg}: give its signals, {{name: 'START|SIZE@ORDER+'}}")
    for name, spec in signals.items():
      m = BITS.fullmatch(str(spec).strip())
      if not re.fullmatch(r"\w+", name) or m is None:  # a DBC signal name: letters, digits, _
        raise ValueError(f"{msg}.{name}={spec}: give NAME=START|SIZE@ORDER+ (ORDER 1 Intel, 0 Motorola; + or - for "
                         "the sign), optionally (FACTOR,OFFSET), e.g. 'B1=15|8@0+'")
      start, size, order, sign, factor, offset = m.groups()
      lines.append(f' SG_ {name} : {start}|{size}@{order}{sign} ({factor or 1},{offset or 0}) [0|0] "" XXX')
  for msg, d in messages.items():
    for name, names in (d.get("values") or {}).items():
      pairs = " ".join(f'{int(v)} "{label}"' for v, label in names.items())
      lines.append(f"VAL_ {d['address']} {name} {pairs} ;")
  return "\n".join(lines) + "\n"


def dbc_text(name_or_path) -> tuple[str, str, bytes]:
  """a DBC's name (as opendbc names it), file and text, looked up as opendbc does: a .dbc path, else an opendbc name,
  generated ones (file "generated:<name>") before files. A DBC given inline (inline_dbc), or as a dict or text here,
  is named inline_<sha256 prefix>, its file its reference"""
  if is_inline(name_or_path):
    name_or_path = inline_dbc(name_or_path)
  if isinstance(name_or_path, str) and name_or_path.startswith("inline:"):
    if (text := _inline.get(name_or_path)) is None:
      raise FileNotFoundError(f"DBC not found: {name_or_path} (an inline DBC of another process)")
    return f"inline_{name_or_path[7:15]}", name_or_path, text
  env.use_openpilot()
  from opendbc import DBC_PATH, get_generated_dbcs
  p = Path(name_or_path)
  if p.is_file():
    return p.name.replace(".dbc", ""), str(p.resolve()), p.read_bytes()
  name = str(name_or_path)
  if (generated := get_generated_dbcs().get(name)) is not None:
    return name, f"generated:{name}", generated.encode()
  if (f := Path(DBC_PATH) / f"{name}.dbc").is_file():
    return name, str(f), f.read_bytes()
  raise FileNotFoundError(f"DBC not found: {name}")


def load_dbc(name_or_path):
  """opendbc's DBC for a .dbc path or an opendbc name (generated ones included), parsed by opendbc from the text it
  has now: cached by that text, not by name as opendbc's own cache is, so a DBC edited while a session runs is parsed
  again instead of served stale. Warns (DBCLayoutWarning) when signals don't fit their messages, once per text"""
  return parse_dbc(name_or_path)[0]


def parse_dbc(name_or_path):
  """load_dbc's DBC, and the sha256 of the very text it was parsed from"""
  name, _, text = dbc_text(name_or_path)
  key = (name, hashlib.sha256(text).hexdigest())
  with _lock:  # threads loading the same DBC at once parse it, and warn, once
    if (dbc := _parsed.get(key)) is None:
      cls = _dbc_module().DBC.__wrapped__  # the class under opendbc's by-name cache
      dbc = cls.__new__(cls)
      dbc._parse_content(name, text.decode())
      _parsed[key] = dbc
      if key[1] not in _warned and not os.environ.get("RLOGSCAN_QUIET") and (problems := layout_problems(dbc)):
        _warned.add(key[1])
        warnings.warn(f"DBC {dbc.name}: {'; '.join(problems)}", DBCLayoutWarning, stacklevel=3)
  return dbc, key[1]


_parsed: dict[tuple[str, str], object] = {}
_warned: set[str] = set()  # the texts warned of, by sha256: the same text under another name isn't warned of again
_lock = threading.Lock()


def value_names(name_or_path) -> dict[tuple[int, str], dict[int, str]]:
  """the DBC's value tables (its ``VAL_`` lines), {(address, signal): {value: name}}: read from the text, as
  opendbc's parser keeps them with the quotes that separate names of several words dropped"""
  text = dbc_text(name_or_path)[2].decode(errors="replace")
  out = {}
  for address, signal, body in re.findall(r"^VAL_\s+(\d+)\s+(\w+)\s+(.*?);", text, re.MULTILINE):
    out[(int(address), signal)] = {int(v): name for v, name in re.findall(r"(-?\d+)\s+\"([^\"]*)\"", body)}
  return out


def find_message(dbc, message: str | int):
  """the DBC's message by name or address; KeyError when it has none"""
  msg = dbc.addr_to_msg.get(message) if isinstance(message, int) else dbc.name_to_msg.get(message)
  if msg is None:
    raise KeyError(f"no message {message!r} in DBC {dbc.name}")
  return msg


# an ad hoc signal in DBC notation: START|SIZE@ORDER SIGN, ORDER 1 Intel (little-endian) or 0 Motorola, and an
# optional (FACTOR,OFFSET)
BITS = re.compile(r"(\d+)\|(\d+)@([01])([+-])(?:\s*\(\s*([^,()\s]+)\s*,\s*([^,()\s]+)\s*\))?")


def bits_dbc(address: int, specs: dict[str, str]):
  """a DBC of one message at address, BITS, whose signals are specs, {name: "START|SIZE@ORDER+"} in DBC notation with
  an optional "(FACTOR,OFFSET)", parsed by opendbc: decode reads them as it reads any DBC's. ValueError for a spec that
  isn't one, or reaches past byte 7 (Log.can keeps a frame's first 8 bytes)"""
  try:
    with warnings.catch_warnings():  # a layout past byte 7 is the error below, not a warning
      warnings.simplefilter("ignore", DBCLayoutWarning)
      dbc = load_dbc({"BITS": {"address": address, "signals": specs}})
  except ValueError as e:
    raise ValueError(str(e).removeprefix("BITS.")) from None
  for sig in dbc.addr_to_msg[address].sigs.values():
    if max(sig.msb, sig.lsb) // 8 > 7:
      raise ValueError(f"{sig.name}={specs[sig.name]} reaches past byte 7: only a frame's first 8 bytes are read")
  return dbc


def raw(frames: Frames, address: int, src: int) -> dict[str, np.ndarray]:
  """every frame at address on src as it is, no DBC: {"t", "length", "data"}, data its bytes in hex (the first 8,
  as Log.can keeps them)"""
  sel = (frames.src == src) & (frames.address == address)
  dat, length = frames.dat[sel], frames.length[sel]
  data = [int(d).to_bytes(8, "little")[:min(int(n), 8)].hex()
          for d, n in zip(dat.tolist(), length.tolist(), strict=True)]
  return {"t": frames.t[sel], "length": length.astype(np.int64), "data": np.array(data, dtype=object)}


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


class _Columns:
  """frames of one length as the bytearray a checksum function takes: d[i] is byte i of every frame (int64), so
  the function's arithmetic runs over all of them at once"""
  def __init__(self, columns):
    self.columns = columns

  def __len__(self):
    return len(self.columns)

  def __getitem__(self, i):
    return _Columns(self.columns[i]) if isinstance(i, slice) else self.columns[i]

  def __iter__(self):
    return iter(self.columns)


SAMPLE = 64  # frames whose vectorized checksum is checked against the function called on the frame alone


def _checksums_ok(sigs, address, raws: dict, dat: np.ndarray, n: int) -> np.ndarray:
  """whether each frame (all n bytes long) carries the checksums opendbc's functions give. A function is called
  once on all the frames' bytes as columns, and its result checked against calls on single frames (SAMPLE of them,
  spread over the frames); a function that fails on columns, or differs, is called per distinct frame"""
  def one(i, sig):
    try:
      return sig.calc_checksum(address, sig, bytearray(int(dat[i]).to_bytes(8, "little")[:n]))
    except IndexError:  # a frame too short for the checksum function
      return None

  ok = np.ones(len(dat), bool)
  sample = np.unique(np.linspace(0, len(dat) - 1, min(SAMPLE, len(dat))).astype(int)).tolist()
  for sig in sigs:
    try:
      d = _Columns([((dat >> np.uint64(8 * k)) & np.uint64(0xFF)).astype(np.int64) for k in range(n)])
      want = np.broadcast_to(np.asarray(sig.calc_checksum(address, sig, d), np.int64), len(dat))
      if all(int(want[i]) == one(i, sig) for i in sample):
        ok &= raws[sig.name].astype(np.int64) == want
        continue
    except Exception:  # noqa: BLE001, S110 - any failure on columns: called frame by frame below
      pass
    _, first, inverse = np.unique(dat, return_index=True, return_inverse=True)
    each = np.array([(c := one(i, sig)) is not None and int(raws[sig.name][i]) == c for i in first.tolist()], bool)
    ok &= each[inverse.reshape(-1)]
  return ok


def decode(frames: Frames, dbc, message: str | int, src: int) -> dict[str, np.ndarray]:
  """every frame of the message on src, decoded as opendbc does: {"t", a column per signal}, and checksum_ok and
  counter_ok where the message has a checksum or a counter"""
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
    ok = np.zeros(len(dat), bool)  # frames longer than 8 bytes: the reader keeps only 8, so never ok
    for n in np.unique(length[length <= 8]).tolist():
      rows = length == n
      ok[rows] = _checksums_ok(checksums, msg.address, {s.name: raws[s.name][rows] for s in checksums}, dat[rows], n)
    out["checksum_ok"] = ok

  counters = [s for s in msg.sigs.values() if s.type == _dbc_module().SignalType.COUNTER]
  if counters:
    counter = sum(raws[s.name].astype(np.int64) << s.counter_shift for s in counters)
    ok = np.ones(len(dat), bool)
    ok[1:] = counter[1:] == (counter[:-1] + 1) % (counters[-1].max_counter + 1)
    out["counter_ok"] = ok
  return out
