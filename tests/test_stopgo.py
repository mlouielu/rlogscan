"""find_stops on made-up carState and carControl rows: the stops, what ended each, and the flags.

CCS logs carry no carState, so these rows stand for a drive; the page itself is tested on a CCS segment in
test_cli."""
from types import SimpleNamespace

import numpy as np

from rlogscan.stopgo import STOP_EVENTS, find_stops

STANDSTILL, V_EGO, GAS, BRAKE, LONG_ACTIVE = STOP_EVENTS


def route(starts):
  return SimpleNamespace(segments=[SimpleNamespace(name=f"r--{i}", start=s) for i, s in enumerate(starts)])


def events(t, standstill, v, gas, brake, long_active):
  t = np.asarray(t, float)
  return {e: (t, np.asarray(x, float)) for e, x in zip(STOP_EVENTS, (standstill, v, gas, brake, long_active),
                                                        strict=True)}


def test_stops_and_what_ended_them():
  # 0.5 s rows from 100 s: a stop resumed by openpilot, one by the driver's gas, one the route ends in
  t = 100 + 0.5 * np.arange(24)
  still = [0, 1, 1, 1, 0, 0, 0, 0, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1]
  v = [5, 0, 0, 0, 0.5, 1.5, 3, 3, 0, 0, 0, 0.5, 2, 3, 3, 3, 3, 3, 3, 3, 0, 0, 0, 0]
  gas = [0] * 10 + [1] + [0] * 13
  brake = [0] * 20 + [1] * 4
  active = [1] * 24
  stops = find_stops(route([99.0, 105.0]), events(t, still, v, gas, brake, active))
  assert [(s["t0"], s["t1"], s["segment"]) for s in stops] == [(100.5, 102.0, "r--0"), (104.0, 105.5, "r--0"),
                                                               (110.0, 111.5, "r--1")]
  assert [s["resumed_by"] for s in stops] == ["openpilot", "driver (gas)", "route ended"]
  assert stops[0]["to_1_m_s"] == 0.5 and stops[0]["in_segment"] == 1.5 and stops[2]["in_segment"] == 5.0
  assert stops[2]["flags"] == ["driver braked"] and stops[0]["flags"] == []


def test_a_stop_across_segments_is_one_and_disengaging_is_flagged():
  t = 100 + 0.5 * np.arange(10)
  still = [0, 1, 1, 1, 1, 1, 1, 0, 0, 0]
  v = [3, 0, 0, 0, 0, 0, 0, 0.5, 2, 2]
  active = [1, 1, 1, 1, 0, 0, 0, 0, 0, 0]
  stops = find_stops(route([99.0, 101.5]), events(t, still, v, [0] * 10, [0] * 10, active))
  assert len(stops) == 1 and stops[0]["hold"] == 3.0  # a segment starting at 101.5 doesn't split it
  assert stops[0]["long_active"] and stops[0]["resumed_by"] == "not engaged"
  assert stops[0]["flags"] == ["long control disengaged"]


def test_no_carstate_no_stops():
  assert find_stops(route([0.0]), {}) == []
