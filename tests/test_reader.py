"""The reader against LogReader on CCS segments: same rows, same values (NaN-aware)."""
import numpy as np
import pytest

from rlogscan import env
from rlogscan.reader import ALL, BUILT_CEREAL_HASH, Log, picked


def seconds(mono_times):
  return np.array(mono_times, np.uint64) / 1e9


def number(v):
  """a pycapnp value as the reader gives it: enums as their raw value"""
  return float(v.raw if hasattr(v, "raw") else v)


def first8(dat):
  return int.from_bytes(dat[:8].ljust(8, b"\0"), "little")


@pytest.fixture(scope="module")
def log(segment):
  return Log(segment.path)


def only(msgs, which):
  return [m for m in msgs if m.which() == which]


def test_built_from_this_cereal():
  assert BUILT_CEREAL_HASH == env.cereal_hash()


@pytest.mark.parametrize("which", ["can", "sendcan"])
def test_can(segment, log, which):
  msgs = segment.msgs
  frames = [(m.logMonoTime, c) for m in only(msgs, which) for c in getattr(m, which)]
  t, addr, src, dat, length = log.can(which)
  assert len(t) == len(frames)
  np.testing.assert_array_equal(t, seconds([mt for mt, _ in frames]))
  np.testing.assert_array_equal(addr, [c.address for _, c in frames])
  np.testing.assert_array_equal(src, [c.src for _, c in frames])
  np.testing.assert_array_equal(dat, np.array([first8(c.dat) for _, c in frames], np.uint64))
  np.testing.assert_array_equal(length, [len(c.dat) for _, c in frames])


def test_can_has_echoes(log):
  src = log.can().src
  assert (src >= 128).any()


def test_picked(segment, log):
  msgs = segment.msgs
  _, addr, src, _, _ = log.can()
  # the two busiest (src, address), one of them an echo of a sent frame
  pairs, counts = np.unique(np.stack([src.astype(np.uint32), addr]), axis=1, return_counts=True)
  order = np.argsort(-counts)
  want = [tuple(int(v) for v in pairs[:, order[0]])]
  want.append(next(tuple(int(v) for v in pairs[:, i]) for i in order if pairs[0, i] >= 128))
  keys_want = {s * 2048 + a for s, a in want}

  expect = [(m.logMonoTime, c.src * 2048 + c.address, first8(c.dat)) for m in only(msgs, "can") for c in m.can
            if c.address < 2048 and c.src * 2048 + c.address in keys_want and len(c.dat) == 8]
  times, keys, vals, start = picked(log.raw, want)
  np.testing.assert_array_equal(times, [e[0] for e in expect])
  np.testing.assert_array_equal(keys, [e[1] for e in expect])
  np.testing.assert_array_equal(vals, np.array([e[2] for e in expect], np.uint64))
  assert start == min(m.logMonoTime for m in only(msgs, "can"))


def test_scalars_enum_bool(segment, log):
  msgs = segment.msgs
  fields = ["wheelbase", "steerRatio", "steerControlType", "openpilotLongitudinalControl", "transmissionType"]
  cps = only(msgs, "carParams")
  t, a = log.get("carParams", fields)
  np.testing.assert_array_equal(t, seconds([m.logMonoTime for m in cps]))
  expect = [[number(getattr(m.carParams, f)) for f in fields] for m in cps]
  np.testing.assert_array_equal(a, expect)


def test_struct_path_and_list_elements(segment, log):
  msgs = segment.msgs
  cps = only(msgs, "carParams")
  _, a = log.get("carParams", [("kiBP", 0), ("kiV", 0), ("kiBP", "len"), ("kiV", 99)], path=["longitudinalTuning"])
  for row, m in zip(a, cps, strict=True):
    lt = m.carParams.longitudinalTuning
    expect = [lt.kiBP[0] if len(lt.kiBP) else np.nan, lt.kiV[0] if len(lt.kiV) else np.nan, len(lt.kiBP), np.nan]
    np.testing.assert_array_equal(row, expect)


def test_list_of_struct_element(segment, log):
  msgs = segment.msgs
  cps = only(msgs, "carParams")
  _, a = log.get("carParams", ["address", "bus", "ecu"], path=[("carFw", 0)])
  for row, m in zip(a, cps, strict=True):
    fw = m.carParams.carFw[0]
    np.testing.assert_array_equal(row, [fw.address, fw.bus, fw.ecu.raw])
  # an element past the end is a row of NaN, not an error
  _, a = log.get("carParams", ["address"], path=[("carFw", 999)])
  assert len(a) == len(cps) and np.isnan(a).all()


def test_all_elements(segment, log):
  msgs = segment.msgs
  fields = ["voltage", "ignitionLine", "pandaType", "safetyModel", "uptime"]
  ps = only(msgs, "pandaStates")
  rows = [(m.logMonoTime, p) for m in ps for p in m.pandaStates]
  t, a = log.get("pandaStates", fields, path=[ALL])
  np.testing.assert_array_equal(t, seconds([mt for mt, _ in rows]))
  for row, (_, p) in zip(a, rows, strict=True):
    np.testing.assert_array_equal(row, [p.voltage, p.ignitionLine, p.pandaType.raw, p.safetyModel.raw, p.uptime])


def test_all_on_can_matches_frames(log):
  t, addr, src, _, _ = log.can()
  t2, a = log.get("can", ["address", "src"], path=[ALL])
  np.testing.assert_array_equal(t2, t)
  np.testing.assert_array_equal(a, np.stack([addr, src], axis=1))


def test_span(segment, log):
  times = [m.logMonoTime for m in segment.msgs]
  assert log.span() == (min(times) / 1e9, max(times) / 1e9, len(times))
  assert Log(raw=b"").span() == (0.0, 0.0, 0)


def test_span_leaves_out_init_data():
  """a device segment repeats initData at its top, stamped when the route's logging began (CCS segments have none,
  so the log is made here)"""
  env.use_openpilot()
  from openpilot.cereal import log as capnp_log
  events = [capnp_log.Event.new_message(logMonoTime=1_000_000_000)]
  events[0].init("initData")
  for t in (400, 401):
    e = capnp_log.Event.new_message(logMonoTime=t * 1_000_000_000)
    e.init("can", 1)[0].address = 0x100
    events.append(e)
  assert Log(raw=b"".join(e.to_bytes() for e in events)).span() == (400.0, 401.0, 2)


def test_text(segment, log):
  cps = [m for m in segment.msgs if m.which() == "carParams"]
  for field in ("carFingerprint", "brand", "carVin"):
    t, texts = log.text("carParams", field)
    np.testing.assert_array_equal(t, seconds([m.logMonoTime for m in cps]))
    assert texts == [getattr(m.carParams, field) for m in cps]
  assert texts and all(texts)  # not trivially empty: every log names its car


def test_text_down_a_path(segment, log):
  cps = [m for m in segment.msgs if m.which() == "carParams"]
  _, texts = log.text("carParams", "brand", path=[("carFw", 0)])
  assert texts == [m.carParams.carFw[0].brand for m in cps]
  _, texts = log.text("carParams", "brand", path=[("carFw", 999)])
  assert texts == [None] * len(cps)


@pytest.mark.parametrize("field, path", [("wheelbase", ()), ("notAField", ()), ("brand", ["notAStep"])])
def test_text_bad_fields_fail(log, field, path):
  with pytest.raises(ValueError):
    log.text("carParams", field, path=path)


@pytest.mark.parametrize("event, fields, path", [
  ("notAnEvent", ["x"], ()),
  ("carParams", ["notAField"], ()),
  ("carParams", ["x"], ["notAStep"]),
  ("carParams", ["wheelbase"], [ALL]),
])
def test_bad_names_fail(log, event, fields, path):
  with pytest.raises(ValueError):
    log.get(event, fields, path=path)
