"""CarSegments: sampling, map, and check against Route on CCS segments."""
import numpy as np
import pytest

from rlogscan import ccs
from rlogscan.carsegments import MAX_VALUES, CarSegments, Check, stats
from rlogscan.route import Route

PLATFORM = "TOYOTA_RAV4_TSS2"
SEGMENTS = [f"4abab22322be1c0a/2025-06-08--15-31-05/{n}" for n in (11, 12, 13)]
MAZDA = "8a9dac95d24c4e8d/2025-04-15--07-27-00/2"


@pytest.fixture(scope="module")
def rav4():
  cs = CarSegments(PLATFORM, segments=SEGMENTS)
  assert cs.download() == {}
  return cs


def test_sampling():
  first = CarSegments(PLATFORM, n=5)
  assert first.segments == ccs.database()[PLATFORM][:5]
  a, b = CarSegments(PLATFORM, n=5, seed=1), CarSegments(PLATFORM, n=5, seed=1)
  assert a.segments == b.segments and a.segments != first.segments  # reproducible, and a sample
  both = CarSegments([PLATFORM, "MAZDA_CX5_2022"], segments=[SEGMENTS[0], MAZDA])
  assert both.platform_of[MAZDA] == "MAZDA_CX5_2022" and both.platform_of[SEGMENTS[0]] == PLATFORM
  with pytest.raises(KeyError):
    CarSegments("NOT_A_PLATFORM")
  with pytest.raises(ValueError, match="not TOYOTA_RAV4_TSS2 segments"):
    CarSegments(PLATFORM, segments=[MAZDA])


def test_stats_agree_with_logreader(segment):
  """events and their span without initData, and CAN frames, as LogReader reads the segment"""
  events = [m for m in segment.msgs if m.which() != "initData"]
  t = [m.logMonoTime for m in events]
  st = stats(segment.path)
  assert st["events"] == len(events) and st["seconds"] == pytest.approx((max(t) - min(t)) / 1e9)
  assert st["frames"] == sum(len(m.can) for m in events if m.which() == "can")
  assert st["bytes"] == segment.path.stat().st_size


def test_cached_stats_read_each_log_once(tmp_path, monkeypatch):
  import os
  import shutil

  from rlogscan import carsegments
  path = ccs.local_path(MAZDA, tmp_path)
  path.parent.mkdir(parents=True)
  shutil.copy(ccs.fetch(MAZDA), path)
  got, errors = carsegments.cached_stats([MAZDA], tmp_path)
  assert got == {MAZDA: stats(path)} and errors == {}

  def unread(p):
    raise RuntimeError("read again")
  monkeypatch.setattr(carsegments, "stats", unread)
  assert carsegments.cached_stats([MAZDA], tmp_path) == (got, {})
  os.utime(path, ns=(0, 0))  # a replaced file: read again
  assert carsegments.cached_stats([MAZDA], tmp_path) == ({}, {MAZDA: "RuntimeError: read again"})


def test_the_download_path_is_required(monkeypatch):
  monkeypatch.delenv("RLOGSCAN_CCS", raising=False)
  with pytest.raises(ValueError, match="no CCS download path"):
    CarSegments(PLATFORM)


def test_map_reports_each_failure(rav4):
  def fn(seg):
    if seg.name.endswith("/12"):
      raise RuntimeError("boom")
    return len(seg.frames.t)
  results, errors = rav4.map(fn)
  assert sorted(results) == [SEGMENTS[0], SEGMENTS[2]] and all(n > 100_000 for n in results.values())
  assert errors == {SEGMENTS[1]: "RuntimeError: boom"}


def test_check_agrees_with_route(rav4):
  chk = rav4.check("STEER_TORQUE_SENSOR", src=0)
  tab = Route([ccs.local_path(s) for s in SEGMENTS]).msg("STEER_TORQUE_SENSOR", src=0)
  s = chk.summary
  assert (s["segments"], s["with_message"], s["frames"], s["errors"]) == (3, 3, len(tab), 0)
  assert s["checksum_ok"] == tab["checksum_ok"].mean() == 1.0 and s["worst"] is None
  np.testing.assert_array_equal(chk.per_segment["rows"], [np.sum(tab["segment"] == i) for i in range(3)])
  for i, name in enumerate(chk.signals["signal"]):
    v = tab[name]
    assert (chk.signals["min"][i], chk.signals["max"][i]) == (np.nanmin(v), np.nanmax(v)), name
    per = [len(np.unique(v[tab["segment"] == g])) > 1 for g in range(3)]
    assert chk.signals["changes"][i] == sum(per) / 3, name
    values = np.unique(v)
    assert chk.signals["values"][i] == (values.tolist() if len(values) <= MAX_VALUES else None), name
  assert [d["name"] for d in chk.meta["dbc"]] == ["toyota_nodsu_pt_generated"] and chk.meta["segments"] == SEGMENTS
  rates, gaps = [], []
  for g in range(3):
    t = tab["t"][tab["segment"] == g]
    rates.append((len(t) - 1) / (t[-1] - t[0]))
    gaps.append(np.diff(t).max())
  assert chk.summary["rate"].keys() == {0} and chk.summary["rate"][0]["hz"] == np.median(rates)
  assert 49 < chk.summary["rate"][0]["hz"] < 51  # STEER_TORQUE_SENSOR is a 50 Hz message
  assert chk.summary["rate"][0]["max_gap"] == max(gaps) and chk.summary["rate"][0]["max_gap_in"] == SEGMENTS[
    int(np.argmax(gaps))]
  np.testing.assert_array_equal(chk.per_segment["max_gap"], gaps)
  md = chk.markdown()
  assert md.startswith("**STEER_TORQUE_SENSOR** on TOYOTA_RAV4_TSS2: 3 of 3 segments")
  assert "| STEER_TORQUE_DRIVER |" in md


def test_check_of_an_unknown_message_reports_errors(rav4):
  chk = rav4.check("NOT_A_MESSAGE")
  assert chk.summary["with_message"] == 0 and len(chk.errors) == 3
  assert all(e.startswith("KeyError") for e in chk.errors.values())
  assert "0 of 0 segments" in chk.markdown()


def fake(rows, ok, values, lo=None, hi=None, changes=None):
  """a segment's summary as check makes it: values None for too many to list"""
  lo, hi = (min(values), max(values)) if values else (lo, hi)
  return {"rows": rows, "srcs": [0], "meta": {"message": "M", "dbc": [], "opendbc_commit": None, "cereal": None},
          "checksum_ok": ok, "signals": {"S": {"min": lo, "max": hi, "values": values,
                                              "changes": len(values) > 1 if values else changes}}}


def test_worst_is_the_lowest_segment_below_full():
  results = {"a/r/1": fake(100, 100, [0]), "a/r/2": fake(100, 90, [0, 1]), "a/r/3": fake(100, 99, [1])}
  chk = Check.combine("M", 0, results, {}, dict.fromkeys(results, "P"))
  assert (chk.summary["worst"], chk.summary["worst_ok"]) == ("a/r/2", 0.9)
  assert chk.summary["checksum_ok"] == 289 / 300
  assert chk.signals["values"][0] == [0, 1] and chk.signals["changes"][0] == 1 / 3
  full = Check.combine("M", 0, {"a/r/1": fake(100, 100, [0])}, {}, {"a/r/1": "P"})
  assert full.summary["worst"] is None


def test_many_values_are_not_listed():
  results = {"a/r/1": fake(10, 10, None, 0, 99, True), "a/r/2": fake(10, 10, [0])}
  chk = Check.combine("M", 0, results, {}, dict.fromkeys(results, "P"))
  assert chk.signals["values"][0] is None and (chk.signals["min"][0], chk.signals["max"][0]) == (0, 99)
  assert "| many |" in chk.markdown()


def test_values_of_one_length_stay_lists():
  results = {"a/r/1": fake(10, 10, [0, 1])}
  chk = Check.combine("M", 0, results, {}, dict.fromkeys(results, "P"))
  assert chk.signals["values"].shape == (1,) and chk.signals["values"][0] == [0, 1]
