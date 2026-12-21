"""The numpy decoder against opendbc: Signal.get_raw_value on random frames, and CANParser on CCS segments."""
import math
import types
import warnings

import numpy as np
import pytest

from rlogscan import env
from rlogscan.decode import (
  DBCLayoutWarning,
  _checksums_ok,
  bits_dbc,
  decode,
  layout_problems,
  load_dbc,
  raw,
  raw_values,
  value_names,
)
from rlogscan.reader import Frames, Log

DBCS = ["mazda_2017", "mazda_radar", "toyota_nodsu_pt_generated", "toyota_tss2_adas"]


def frames(address, dats, lengths, src=0, t=None):
  n = len(dats)
  return Frames(np.arange(n, dtype=np.float64) if t is None else t, np.full(n, address, np.uint32),
                np.full(n, src, np.uint8), np.array(dats, np.uint64), np.array(lengths, np.uint8))


def reference(sig, data: bytes) -> int:
  """CANParser's value before factor and offset"""
  v = sig.get_raw_value(data)
  if sig.is_signed:
    v -= ((v >> (sig.size - 1)) & 0x1) * (1 << sig.size)
  return v


def platform_dbcs(platform):
  env.use_openpilot()
  from opendbc.car.values import PLATFORMS
  return list(PLATFORMS[platform].config.dbc_dict.values())


@pytest.fixture(scope="module")
def log(segment):
  return Log(segment.path)


@pytest.mark.parametrize("dbc_name", DBCS)
def test_random_frames_match_opendbc(dbc_name):
  dbc = load_dbc(dbc_name)
  rng = np.random.default_rng(0)
  n = 400
  dats = rng.integers(0, 2**64, n, dtype=np.uint64, endpoint=False)
  lengths = rng.integers(0, 9, n)
  lengths[:n // 2] = 8  # mostly full frames, as on the road
  data = [int(d).to_bytes(8, "little")[:k] for d, k in zip(dats.tolist(), lengths.tolist(), strict=True)]
  for msg in dbc.msgs.values():
    f = frames(msg.address, dats, lengths)
    cols = decode(f, dbc, msg.name, src=0)
    for sig in msg.sigs.values():
      raw = raw_values(sig, f.dat, f.length)
      expect_raw = [reference(sig, d) for d in data]
      assert raw.tolist() == expect_raw, f"{dbc_name} {msg.name}.{sig.name}"  # ints: 64-bit signals exceed float64
      np.testing.assert_array_equal(cols[sig.name], [v * sig.factor + sig.offset for v in expect_raw])


def test_signals_match_canparser(segment, log):
  env.use_openpilot()
  from opendbc.can.parser import CANParser
  f = log.can()
  strings = [(m.logMonoTime, [(c.address, c.dat, c.src) for c in m.can]) for m in segment.msgs if m.which() == "can"]
  compared = 0
  for dbc_name in platform_dbcs(segment.platform):
    dbc = load_dbc(dbc_name)
    for src in np.unique(f.src).tolist():
      present = set(np.unique(f.address[f.src == src]).tolist())
      msgs = [m for a, m in dbc.msgs.items() if a in present]
      if not msgs:
        continue
      parser = CANParser(dbc_name, [(m.name, math.nan) for m in msgs], src)
      for st in parser.message_states.values():  # every frame's values, as decode gives them
        st.ignore_checksum = st.ignore_counter = True
      parser.update(strings)
      for m in msgs:
        cols = decode(f, dbc, m.name, src)
        st = parser.message_states[m.address]
        for i, sig in enumerate(st.signals):
          np.testing.assert_array_equal(cols[sig.name], st.all_vals[i], err_msg=f"{dbc_name} src {src} {m.name}")
        compared += 1
  assert compared > 20


# per platform: its pt DBC, how many of its messages with a computed checksum the segment has at least, and one of
# them to corrupt in byte 0, which every one of these checksums covers
CHECKSUMS = {
  "MAZDA_CX5_2022": ("mazda_2017", 1, "ENGINE_DATA"),
  "TOYOTA_RAV4_TSS2": ("toyota_nodsu_pt_generated", 5, "STEER_TORQUE_SENSOR"),
}


def test_checksum_ok_on_the_road_and_fails_on_corruption(segment, log):
  dbc_name, at_least, corrupt = CHECKSUMS[segment.platform]
  dbc = load_dbc(dbc_name)
  if not any(s.calc_checksum for m in dbc.msgs.values() for s in m.sigs.values()):
    pytest.skip(f"this opendbc computes no checksum in {dbc_name}")
  f = log.can()
  checked = 0
  for msg in dbc.msgs.values():
    if not any(s.calc_checksum for s in msg.sigs.values()):
      continue
    cols = decode(f, dbc, msg.name, src=0)
    if len(cols["t"]) == 0:
      continue
    assert cols["checksum_ok"].all(), msg.name
    checked += 1
  assert checked >= at_least

  msg = dbc.name_to_msg[corrupt]
  sel = (f.src == 0) & (f.address == msg.address)
  bad = f._replace(dat=np.where(sel, f.dat ^ np.uint64(1), f.dat))  # flip a bit of byte 0, outside the checksum
  assert not decode(bad, dbc, msg.name, src=0)["checksum_ok"].any()


def test_checksum_ok_is_opendbcs_function_frame_by_frame(segment, log):
  """over all frames at once (or per distinct frame), as the function called on each frame alone: on the road, and
  with every third frame's checksum byte corrupted"""
  dbc_name, _, _ = CHECKSUMS[segment.platform]
  dbc = load_dbc(dbc_name)
  f = log.can()
  for msg in dbc.msgs.values():
    sigs = [s for s in msg.sigs.values() if s.calc_checksum]
    sel = (f.src == 0) & (f.address == msg.address)
    if not sigs or not sel.any():
      continue
    third = sel & (np.cumsum(sel) % 3 == 0)
    for g in (f, f._replace(dat=np.where(third, f.dat ^ np.uint64(0xFF) << np.uint64(8 * (sigs[0].lsb // 8)), f.dat))):
      cols = decode(g, dbc, msg.name, src=0)
      want = []
      for d, n in zip(g.dat[sel].tolist(), g.length[sel].tolist(), strict=True):
        data = bytearray(d.to_bytes(8, "little")[:n])
        want.append(all(reference(s, bytes(data)) == s.calc_checksum(msg.address, s, data) for s in sigs))
      np.testing.assert_array_equal(cols["checksum_ok"], want, err_msg=msg.name)


def _sig(fn):
  return types.SimpleNamespace(name="CHECKSUM", calc_checksum=fn)


@pytest.mark.parametrize("fn", [
  lambda a, s, d: (d[0] + d[1] + a) & 0xFF,                                 # runs on columns
  lambda a, s, d: sum(b.bit_count() for b in d) & 0xFF,                     # fails on columns: per frame
  lambda a, s, d: d[0] if isinstance(d, bytearray) else 0,                  # differs on columns: per frame
  lambda a, s, d: d[5],                                                     # past the 4-byte frames: never ok
])
def test_checksums_ok_take_columns_only_where_they_agree_with_single_frames(fn):
  rng = np.random.default_rng(0)
  dat = rng.integers(0, 1 << 32, 500, dtype=np.uint64)
  dat[::7] = dat[0]  # repeated frames
  sig = _sig(fn)
  want = []
  for d in dat.tolist():
    try:
      want.append(fn(0x123, sig, bytearray(d.to_bytes(8, "little")[:4])))
    except IndexError:
      want.append(None)
  # the checksum signal right in about half the frames, as their bytes say (it is read from them): one repeated
  # frame carries one checksum
  raw = np.array([w if w is not None and d & 0x200 else 7 for d, w in zip(dat.tolist(), want, strict=True)],
                 np.uint64)
  assert 0.3 < np.mean(raw != 7) < 0.7 or all(w is None for w in want)
  expect = [w is not None and int(r) == w for r, w in zip(raw.tolist(), want, strict=True)]
  np.testing.assert_array_equal(_checksums_ok([sig], 0x123, {"CHECKSUM": raw}, dat, 4), expect)


def test_counter_ok():
  env.use_openpilot()
  from opendbc.can.packer import CANPacker
  dbc_name = "toyota_nodsu_pt_generated"
  dbc = load_dbc(dbc_name)
  msg = next(m for m in dbc.msgs.values() if any(s.name == "COUNTER" for s in m.sigs.values()))
  packer = CANPacker(dbc_name)
  counters = [0, 1, 2, 3, 5, 6, 6, 7]
  dats = [packer.make_can_msg(msg.name, 0, {"COUNTER": c})[1] for c in counters]
  f = frames(msg.address, [int.from_bytes(bytes(d[:8]).ljust(8, b"\0"), "little") for d in dats],
             [len(d) for d in dats])
  cols = decode(f, dbc, msg.name, src=0)
  np.testing.assert_array_equal(cols["COUNTER"], counters)
  np.testing.assert_array_equal(cols["counter_ok"], [True, True, True, True, False, True, False, True])


def test_signal_past_its_message_warns_once(tmp_path):
  path = tmp_path / "layout_test.dbc"
  path.write_text('BO_ 100 SHORT: 2 XXX\n SG_ FITS : 7|8@0+ (1,0) [0|255] "" XXX\n'
                  ' SG_ OVER : 15|16@0+ (1,0) [0|65535] "" XXX\n')
  with pytest.warns(DBCLayoutWarning, match=r"SHORT\.OVER reaches byte 2 of the 2-byte message"):
    dbc = load_dbc(path)
  with warnings.catch_warnings():
    warnings.simplefilter("error")
    load_dbc(path)
  assert layout_problems(dbc) == ["SHORT.OVER reaches byte 2 of the 2-byte message"]


LAYOUT = 'BO_ 100 SHORT: 2 XXX\n SG_ OVER : 15|16@0+ (1,0) [0|65535] "" XXX\n'


def test_a_text_warns_once_however_many_threads_or_names_load_it(tmp_path):
  from concurrent.futures import ThreadPoolExecutor
  paths = [tmp_path / f"layout_copy_{i}.dbc" for i in range(8)]
  for p in paths:
    p.write_text(LAYOUT + "\n")  # one text, not the other tests'
  with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    with ThreadPoolExecutor(8) as pool:
      list(pool.map(load_dbc, paths))
  assert [w.category for w in caught] == [DBCLayoutWarning]


def test_rlogscan_quiet_silences_the_layout_warning(tmp_path, monkeypatch):
  monkeypatch.setenv("RLOGSCAN_QUIET", "1")
  path = tmp_path / "layout_quiet.dbc"
  path.write_text(LAYOUT + "\n\n")
  with warnings.catch_warnings():
    warnings.simplefilter("error")
    dbc = load_dbc(path)
  assert layout_problems(dbc)


def test_an_edited_dbc_is_parsed_again(tmp_path):
  path = tmp_path / "edited.dbc"
  path.write_text('BO_ 100 MSG: 8 XXX\n SG_ SIG : 7|8@0+ (1,0) [0|255] "" XXX\n')
  first = load_dbc(path)
  assert load_dbc(path) is first  # unchanged text: the same parse
  path.write_text('BO_ 100 MSG: 8 XXX\n SG_ SIG : 7|8@0+ (2,0) [0|510] "" XXX\n')
  assert load_dbc(path).name_to_msg["MSG"].sigs["SIG"].factor == 2.0
  assert first.name_to_msg["MSG"].sigs["SIG"].factor == 1.0


def test_layout_problems_in_opendbc():
  assert layout_problems(load_dbc("mazda_2017")) == ["HVAC.NEW_SIGNAL_4 reaches byte 8 of the 8-byte message"]
  assert layout_problems(load_dbc("toyota_nodsu_pt_generated")) == []


def test_unknown_message_fails():
  with pytest.raises(KeyError):
    decode(frames(0, [], []), load_dbc("mazda_2017"), "NOT_A_MESSAGE", src=0)


def test_value_names_keep_names_of_several_words():
  names = value_names("mazda_2017")
  assert names[(540, "RADAR_HAS_LEAD")] == {0: "NO LEAD", 1: "HAS LEAD"}
  assert names[(540, "RADAR_LEAD_RELATIVE_DISTANCE")][1] == "FARTHEST"


def spec(sig) -> str:
  """a DBC signal's definition in --bits notation"""
  sign = "-" if sig.is_signed else "+"
  return f"{sig.start_bit}|{sig.size}@{int(sig.is_little_endian)}{sign} ({sig.factor!r},{sig.offset!r})"


def test_bits_read_as_the_dbcs_own_signals(segment, log):
  """every signal of the car's DBCs, given as --bits from its own definition (Motorola and Intel, signed, scaled):
  the same values as through the DBC"""
  f = log.can()
  compared = 0
  for dbc_name in platform_dbcs(segment.platform):
    dbc = load_dbc(dbc_name)
    for src in np.unique(f.src).tolist():
      present = set(np.unique(f.address[f.src == src]).tolist())
      for address, msg in dbc.msgs.items():
        sigs = {n: s for n, s in msg.sigs.items() if max(s.msb, s.lsb) // 8 <= 7}
        if address not in present or not sigs:
          continue
        got = decode(f, bits_dbc(address, {n: spec(s) for n, s in sigs.items()}), address, src)
        want = decode(f, dbc, address, src)
        for n in sigs:
          np.testing.assert_array_equal(got[n], want[n], err_msg=f"{dbc_name} {msg.name}.{n} on src {src}")
        compared += len(sigs)
  assert compared > 100


def test_bits_intel_signed_and_scaled_on_known_bytes():
  f = frames(0x10, [int.from_bytes(bytes([0x34, 0x12, 0xFF, 0x80, 0, 0, 0, 0x01]), "little")], [8])
  c = decode(f, bits_dbc(0x10, {"W": "0|16@1+", "S": "16|8@1-", "K": "24|8@1+ (0.5,-10)", "B": "63|1@1+",
                                "M": "7|16@0+"}), 0x10, 0)
  assert (c["W"][0], c["S"][0], c["K"][0], c["B"][0], c["M"][0]) == (0x1234, -1, 0x80 * 0.5 - 10, 0, 0x3412)


@pytest.mark.parametrize("specs, error", [
  ({"X": "7|8"}, "give NAME=START|SIZE@ORDER+"),
  ({"X": "7|8@2+"}, "give NAME=START|SIZE@ORDER+"),
  ({"X-Y": "7|8@0+"}, "give NAME=START|SIZE@ORDER+"),
  ({"X": "70|8@0+"}, "reaches past byte 7"),
])
def test_bad_bits_fail(specs, error):
  with pytest.raises(ValueError, match=error):
    bits_dbc(0x10, specs)


def test_raw_is_each_frames_bytes(log):
  f = log.can()
  address, src = int(f.address[0]), int(f.src[0])
  r = raw(f, address, src)
  sel = (f.address == address) & (f.src == src)
  want = [int(d).to_bytes(8, "little")[:n].hex()
          for d, n in zip(f.dat[sel].tolist(), f.length[sel].tolist(), strict=True)]
  assert r["data"].tolist() == want and r["length"].tolist() == f.length[sel].tolist() and len(r["t"]) == sel.sum()
