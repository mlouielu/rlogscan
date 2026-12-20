"""find_stops and describe on made-up rows: the stops, what ended each, the chain of milestones and its flags.

CCS logs carry no carState, so these rows stand for a drive; the page itself is tested on a CCS segment in
test_cli."""
from types import SimpleNamespace

import numpy as np

from rlogscan import stopgo
from rlogscan.stopgo import STOP_EVENTS, Data, describe, find_stops, sentence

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


T = np.round(np.arange(0, 20, 0.05), 3)  # a 20 Hz drive of 20 s


def steps(*changes, t=T):
  """a series over t: (time, value) pairs, each value held until the next"""
  v = np.zeros(len(t))
  for at, value in changes:
    v[t >= at] = value
  return t, v


def mazda_stop(gas=None, pulse=True):
  """a stop from 5 s to 15 s: the body latched at 8, the go at 12 and one waver at 12.2, the pulse at 12.5, the radar
  silenced from 5.3 to 12.7 and back at 12.8 with error status 3 for 0.2 s"""
  m = stopgo.BRAND_MILESTONES["MAZDA"]
  series = {
    stopgo.STANDSTILL: steps((5.0, 1), (15.0, 0)), stopgo.V_EGO: steps((0, 5), (5.0, 0), (15.0, 0.5), (16.0, 2)),
    stopgo.SHOULD_STOP: steps((4.8, 1), (12.0, 0), (12.2, 1), (12.4, 0)),
    stopgo.LONG_STATE: steps((0, 1), (4.9, 2), (12.1, 3)), stopgo.LONG_ACTIVE: steps((0, 1)),
    stopgo.A_TARGET: steps((0, -0.5), (11.9, 0.3)), stopgo.ACCEL: steps((0, -0.5), (12.1, 0.2)),
    stopgo.GAS: steps(*([(gas, 1)] if gas else [])), stopgo.BRAKE: steps(), stopgo.CRUISE: steps((0, 1)),
    m["stop_bits"]["openpilot"]: steps((4.85, 1), (8.0, 0)),
    m["pulse"]["openpilot"]: steps(*([(12.5, 1), (12.6, 0)] if pulse else [])),
    m["hold"]: steps((0, 2), (8.0, 3), (12.6, 5), (12.8, 2)),
    m["uds"]: (np.array([5.3, 5.8, 12.7]), np.array([2.0, 3.0, 1.0])),
    m["radar"]: (T[(T < 5.3) | (T >= 12.8)], np.ones(int(((T < 5.3) | (T >= 12.8)).sum()))),
    m["radar_error"]: steps((0, 1), (12.8, 3), (13.0, 1), t=T[(T < 5.3) | (T >= 12.8)]),
  }
  data = Data(series, {}, "MAZDA", [0.0], ["r--0"], [])
  stop = find_stops(route([0.0]), series)
  assert len(stop) == 1
  return stop[0], data


def test_the_chain_of_a_stop_resumed_by_openpilot():
  stop, data = mazda_stop()
  card = describe(stop, data)
  at = {m.what: round(m.t, 3) for m in card["milestones"]}
  assert (card["go"], card["wavers"], card["launched_by"], card["latched"]) == (12.0, 1, "openpilot", 8.0)
  assert at["stop asked"] == 4.8 and at["long control stopping"] == 4.9 and at["stop bits on"] == 4.85
  assert at["stop asked again (waver)"] == 12.2 and at["target accel above 0"] == 11.9
  assert at["accel command above 0"] == 12.1 and at["long control leaves stopping"] == 12.1
  assert at["unlatch pulse (2 frames)"] == 12.5 and at["body releasing"] == 12.6 and at["body idle"] == 12.8
  assert at["radar silenced (UDS 10 02)"] == 5.3 and at["radar released (UDS 10 01)"] == 12.7
  assert at["radar back"] == 12.8 and at["radar error status 3"] == 12.8 and at["radar error cleared"] == 13.0
  assert [m.t for m in card["milestones"]] == sorted(m.t for m in card["milestones"])
  d = {k: None if v is None else round(v, 3) for k, v in card["delays"].items()}
  assert d == {"standstill → body latched": 3.0, "go → pulse": 0.5, "go → body releasing": 0.6,
               "go → accel > 0": 0.1, "go → moving": 3.0}
  assert card["flags"] == ["radar error status 1 → 3 → 1", "go wavered 1 time"]
  assert sentence(1, stop, card, data) == ("Stop 1 · r--0 +5.00 s (route 5.00 s) · stood 10.0 s · body held from "
                                           "+3.0 s · go asked by the planner at +7.00 s, wavered 1 time · launched "
                                           "by openpilot, moving 3.00 s after the go")


def test_the_driver_launching_without_a_pulse_is_marked():
  stop, data = mazda_stop(gas=14.0, pulse=False)
  card = describe(stop, data)
  bad = [m.what for m in card["milestones"] if m.bad]
  assert card["launched_by"] == "the driver's gas" and "gas pressed" in bad and "no unlatch pulse sent" in bad
  assert {"no unlatch pulse", "driver's gas needed"} <= set(card["flags"])
  assert "launched by the driver's gas 2.00 s after the go" in sentence(1, stop, card, data)


def test_a_charts_state_rows_carry_the_routes_values_for_their_colours():
  stop, data = mazda_stop()
  card = describe(stop, data)
  chart = stopgo._chart("Stop", "standstill", stop["t0"], *stopgo.STOP_WINDOW, data, card, stop["t0"])
  rows = {r["raw"]: r for g in chart["groups"] for r in g["rows"]}
  hold = rows[stopgo.BRAND_MILESTONES["MAZDA"]["hold"].name]
  assert hold["values"] == [2, 3, 5]  # the whole route's, so the same colour on every card; 0 is left uncoloured
  assert rows[stopgo.STANDSTILL.name]["values"] == [1]
  assert rows[stopgo.V_EGO.name]["values"] == []  # a line
  assert stopgo._values(np.arange(10.0)) == []  # more values than colours
  names = {1: "INIT", 2: "IDLE", 3: "HOLDING", 5: "RELEASING"}
  assert stopgo._values(np.array([2.0, 3.0]), names) == [1, 2, 3, 5]  # a value table's: the same on every page
