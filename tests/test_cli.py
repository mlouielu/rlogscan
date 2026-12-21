"""The CLI on CCS segments: each command's output against the Python API's, and its errors."""
import csv
import io
import json

import click
import numpy as np
import pytest
from click.testing import CliRunner
from conftest import in_dbc

from rlogscan import ccs
from rlogscan.carsegments import CarSegments, check_segments
from rlogscan.cli import main, parse_dbc, parse_message, parse_path, parse_with
from rlogscan.reader import ALL
from rlogscan.route import Route

ROUTE = "4abab22322be1c0a/2025-06-08--15-31-05"
SEGMENTS = [f"{ROUTE}/{n}" for n in (11, 12, 13)]
MAZDA = "8a9dac95d24c4e8d/2025-04-15--07-27-00/2"
STOCK_MRCC = "ffb6de6f9b0bfadf/0000000a--5aa760d83e/20"  # Mazda's own cruise, the radar alone, through a stop and go
# the radar DBC on bus 0 beside the car's, whether or not the checkout's port selects it
BOTH = ["--dbc", "0=mazda_2017", "--dbc", "0=mazda_radar"]


@pytest.fixture(scope="module")
def route_dir():
  assert ccs.download(SEGMENTS + [MAZDA])[1] == {}
  return str(ccs.cache_root() / "segments" / ROUTE)


def run(*args, code=0):
  result = CliRunner().invoke(main, [str(a) for a in args])
  assert result.exit_code == code, result.output
  return result


def rows(result):
  return list(csv.DictReader(io.StringIO(result.stdout)))


def test_parse_arguments():
  assert parse_message("0x361") == 0x361 and parse_message("865") == 865 and parse_message("CRZ_INFO") == "CRZ_INFO"
  assert parse_dbc(["pt=a.dbc", "mazda_radar"]) == ({"pt": ["a.dbc"]}, ["mazda_radar"])
  assert parse_dbc(["0=a", "0=b", "2=c"]) == ({0: ["a", "b"], 2: ["c"]}, [])
  assert parse_dbc([]) == (None, [])
  assert parse_path("*") == [ALL] and parse_path("a/b[1]") == ["a", ("b", 1)] and parse_path(None) == []


def test_dump(route_dir):
  out = rows(run("dump", route_dir, "--msg", "STEER_TORQUE_SENSOR", "--src", 0))
  tab = Route(route_dir).msg("STEER_TORQUE_SENSOR", src=0)
  assert len(out) == len(tab) and [r["segment"] for r in out[:1]] == [SEGMENTS[0]] and out[-1]["segment"] == SEGMENTS[2]
  assert list(out[0]) == ["segment", *[k for k in tab.names if k not in ("segment", "_row")]]
  np.testing.assert_allclose([float(r["STEER_TORQUE_DRIVER"]) for r in out], tab["STEER_TORQUE_DRIVER"])
  assert {r["checksum_ok"] for r in out} == {"1"}


def test_dump_where_and_fields(route_dir, tmp_path):
  out_file = tmp_path / "out.csv"
  run("dump", route_dir, "--msg", "STEER_TORQUE_SENSOR", "--src", 0, "--where", "STEER_TORQUE_DRIVER > 100",
      "--field", "STEER_TORQUE_DRIVER", "--out", out_file)
  out = list(csv.DictReader(out_file.open()))
  assert out and list(out[0]) == ["segment", "t", "src", "STEER_TORQUE_DRIVER"]
  assert all(float(r["STEER_TORQUE_DRIVER"]) > 100 for r in out)
  run("dump", route_dir, "--msg", "STEER_TORQUE_SENSOR", "--field", "NOPE", code=2)


def test_dump_event(route_dir):
  out = rows(run("dump", route_dir, "--event", "pandaStates", "--path", "*", "--field", "voltage"))
  tab = Route(route_dir).event("pandaStates", ["voltage"], path=[ALL])
  assert len(out) == len(tab) and list(out[0]) == ["segment", "t", "voltage"]


def test_runs(route_dir):
  out = rows(run("runs", route_dir, "--msg", "STEERING_LKA", "--where", "t > 0"))
  runs = Route(route_dir).msg("STEERING_LKA").where("t > 0").runs()
  assert len(out) == len(runs) and [int(r["rows"]) for r in out] == runs["rows"].tolist()
  assert list(out[0]) == ["segment", "src", "start", "end", "duration", "rows", "start_in_segment"]


def test_check_a_route_and_ccs_segments(route_dir):
  out = run("check", route_dir, "--msg", "STEER_TORQUE_SENSOR", "--src", 0).stdout
  assert out.strip() == check_segments(Route(route_dir).segments, "STEER_TORQUE_SENSOR", 0).markdown()
  args = [a for s in SEGMENTS for a in ("--segment", s)]
  out = run("check", "ccs:TOYOTA_RAV4_TSS2", *args, "--msg", "STEER_TORQUE_SENSOR", "--src", 0).stdout
  chk = CarSegments("TOYOTA_RAV4_TSS2", segments=SEGMENTS).check("STEER_TORQUE_SENSOR", 0)
  assert out.strip() == chk.markdown() and "3 of 3 segments, 9000 frames" in out


def test_a_ccs_target_says_what_it_downloads(route_dir):
  absent = next(s for s in ccs.database()["TOYOTA_RAV4_TSS2"] if not ccs.local_path(s).exists())
  args = ["check", "ccs:TOYOTA_RAV4_TSS2", *(a for s in SEGMENTS for a in ("--segment", s)), "--msg",
          "STEER_TORQUE_SENSOR", "--src", 0]
  result = run(*args, "--segment", absent, "--no-download")
  assert f"1 of 4 segments not in {ccs.cache_root()}: reading the 3 there" in result.stderr
  assert "3 of 3 segments" in result.stdout and not ccs.local_path(absent).exists()
  assert "downloading" not in run(*args).stderr  # all there
  assert "are for ccs: targets" in run("dump", route_dir, "--msg", "X", "--no-download", code=2).output


def test_parse_with():
  assert parse_with("CAM_LANEINFO@2:LAS_FAULT,CAMERA_BLINDED") == ("", "CAM_LANEINFO", 2,
                                                                    ["LAS_FAULT", "CAMERA_BLINDED"])
  assert parse_with("cam=0x28f:S1") == ("cam_", 0x28F, None, ["S1"])
  for bad in ("CAM_LANEINFO", "CAM_LANEINFO@x:S1", ":S1"):
    with pytest.raises(click.BadParameter):
      parse_with(bad)


def test_with_joins_another_messages_latest_values():
  mazda = ccs.local_path(MAZDA)
  args = ["--msg", "CRZ_CTRL", "--src", 0, "--with", "CAM_LANEINFO@2:LINE_VISIBLE", "--max-age", 0.6]
  r = Route([mazda])
  tab = r.msg("CRZ_CTRL", src=0).asof(r.msg("CAM_LANEINFO", src=2), ["LINE_VISIBLE"], 0.6)
  out = rows(run("dump", mazda, *args, "--field", "CRZ_ACTIVE"))
  assert list(out[0]) == ["segment", "t", "src", "CRZ_ACTIVE", "LINE_VISIBLE", "CAM_LANEINFO_age"]
  np.testing.assert_array_equal([float(x["LINE_VISIBLE"]) for x in out], tab["LINE_VISIBLE"])
  out = run("check", mazda, *args, "--where", "LINE_VISIBLE == 0").stdout
  assert f"{(tab['LINE_VISIBLE'] == 0).sum()} frames" in out and "| LINE_VISIBLE | 0 | 0 |" in out
  assert "--max-age is for --with" in run("dump", mazda, "--msg", "CRZ_CTRL", "--max-age", 1, code=2).output
  assert "give a prefix" in run("dump", mazda, *args, "--with", "CAM_LANEINFO@2:LINE_VISIBLE", code=1).output
  out = run("dump", mazda, *args, "--with", "cam=CAM_LANEINFO@2:LINE_VISIBLE").stdout
  assert "cam_LINE_VISIBLE" in out.split("\n")[0]


def plotted(path) -> dict:
  page = path.read_text()
  return json.loads(page[page.index("const DATA = ") + 13:page.index(";\nconst panels")])


def test_plot_overlays_each_signals_srcs(route_dir, tmp_path):
  out = tmp_path / "timeline.html"
  result = run("plot", route_dir, "--msg", "STEER_TORQUE_SENSOR@0:STEER_TORQUE_DRIVER",
               "--msg", "STEERING_LKA:STEER_REQUEST,STEER_TORQUE_CMD", "--out", out)
  data = plotted(out)
  r = Route(route_dir)
  tab, lka = r.msg("STEER_TORQUE_SENSOR", src=0), r.msg("STEERING_LKA")
  start = tab.meta["segment_starts"][0]
  # a panel per signal, a series per src in it; a 0/1 signal in lanes
  assert [(p["title"], p["kind"], [s["where"] for s in p["series"]]) for p in data["panels"]] == [
    ("STEER_TORQUE_SENSOR.STEER_TORQUE_DRIVER", "lines", ["src 0: received on bus 0"]),
    ("STEERING_LKA.STEER_REQUEST", "lanes", ["src 2: received on bus 2", "src 128: sent by openpilot on bus 0"]),
    ("STEERING_LKA.STEER_TORQUE_CMD", "lines", ["src 2: received on bus 2", "src 128: sent by openpilot on bus 0"])]
  first = data["panels"][0]["series"][0]
  np.testing.assert_allclose(first["t"], tab["t"] - start, atol=1e-4)
  np.testing.assert_array_equal(first["v"], tab["STEER_TORQUE_DRIVER"])
  assert len(data["panels"][2]["series"][1]["t"]) == (lka["src"] == 128).sum()
  t = tab["t"]  # a value is drawn held for 5 mean intervals at most: past that, a gap
  assert first["hold"] == pytest.approx(5 * (t[-1] - t[0]) / (len(t) - 1))
  assert [s["name"] for s in data["segments"]] == SEGMENTS and data["segments"][0]["t"] == 0
  assert [s["n"] for s in data["segments"]] == [11, 12, 13]  # the readout's "seg N +s"
  assert "5 series in 3 panels" in result.stderr and "<script src" not in out.read_text()  # nothing from outside
  run("plot", route_dir, "--event", "carState:vEgo", "--out", out)
  assert plotted(out)["panels"][0]["title"] == "carState.vEgo"
  two_routes = ["--segment", SEGMENTS[0], "--segment", MAZDA]
  assert "plot one route" in run("plot", "ccs:TOYOTA_RAV4_TSS2,MAZDA_CX5_2022", *two_routes, "--msg", "X", "--out", out,
                                 code=2).output
  assert "no signal ['NOPE']" in run("plot", route_dir, "--msg", "STEERING_LKA:NOPE", "--out", out, code=2).output
  assert "give --msg or --event" in run("plot", route_dir, "--out", out, code=2).output


def carded(path) -> dict:
  page = path.read_text()
  return json.loads(page[page.index("const DATA = ") + 13:page.index(";\nconst css")])


def test_stopgo_loads_the_cars_can_with_value_names(route_dir, tmp_path):
  """CCS logs carry no carState: the stops come from CAN as the car port reads it, the missing openpilot fields are
  noted; the CAN rows the cards read are loaded with their value names"""
  from rlogscan.stopgo import Can, load
  out = tmp_path / "stopgo.html"
  result = run("stopgo", ccs.local_path(MAZDA), "--out", out)
  data = carded(out)
  assert "2 stops" in result.stderr and len(data["cards"]) == len(data["summary"]["rows"]) == 2
  assert "not in this log: carControl.longActive" in data["notes"]
  assert "no carState: standstill, vEgo, gasPressed, brakePressed read from CAN as the car port does" in data["notes"]
  loaded = load(Route([ccs.local_path(MAZDA)]))
  assert loaded.brand == "MAZDA"
  if in_dbc("mazda_2017", "EPB.HOLD_STATE"):
    assert loaded.labels[Can("EPB", "HOLD_STATE", 0)] == {1: "INIT", 2: "IDLE", 3: "HOLDING", 5: "RELEASING"}
  else:  # a row the DBC can't fill is dropped and noted
    assert "not in the DBC: EPB.HOLD_STATE" in loaded.notes and Can("EPB", "HOLD_STATE", 0) not in loaded.series
  t, v = loaded.get(Can("CRZ_INFO", "ACCEL_CMD", 0))
  tab = Route([ccs.local_path(MAZDA)]).msg("CRZ_INFO", src=0)
  np.testing.assert_array_equal(t, tab["t"]) and np.testing.assert_array_equal(v, tab["ACCEL_CMD"])
  assert "are for queries of one message" in run("stopgo", ccs.local_path(MAZDA), "--src", 0, "--out", out,
                                                code=2).output


def test_stopgo_charts_the_launch_to_after_or_the_next_stop_with_each_partys_cruise(tmp_path):
  """the launch charted --after s past the go (25 by default), cut at the next stop's standstill when that comes
  sooner; the PCM's and the radar's cruise each a row, their states named"""
  from rlogscan.stopgo import view
  r = Route([ccs.fetch(STOCK_MRCC)])
  def ends(after):
    cards = view(r, after=after)[1]
    return [round(c["stop"]["t0"] + c["charts"][-1]["offset"] + c["charts"][-1]["b"], 2) for c in cards], cards

  (first, _), cards = ends(25.0)
  t0s, t1s = [c["stop"]["t0"] for c in cards], [c["stop"]["t1"] for c in cards]
  assert first == round(t1s[0] + 25, 2) < t0s[1]  # a 0.3 s stop: one chart, to 25 s past moving
  assert ends(40.0)[0][0] == round(t0s[1], 2)  # 40 s would run into the next stop: cut at its standstill
  last = cards[1]["charts"][-1]
  assert (last["name"], last["a"], last["b"]) == ("Launch", -1.5, 25.0)
  assert view(r, after=5.0)[1][1]["charts"][-1]["b"] == 5.0
  rows = {row["label"]: row for g in last["groups"] if g["group"] == "Cruise" for row in g["rows"]}
  assert rows["PCM cruise"]["raw"] == "PEDALS.ACC_ACTIVE (src 0)" and rows["PCM cruise"]["labels"]["1"] == "engaged"
  assert rows["radar MRCC"]["labels"] == {"0": "standby", "1": "engaged"} and "radar: set allowed" in rows
  assert rows["openpilot's ACC active"]["t"] == []  # stock cruise: openpilot sends no CRZ_INFO, all "no frames"
  out = tmp_path / "s.html"
  run("stopgo", ccs.local_path(STOCK_MRCC), "--after", "8", "--out", out)
  assert "--after" in run("stopgo", ccs.local_path(STOCK_MRCC), "--after", "0", "--out", out, code=2).output


def test_stopgo_positions_are_seg_and_route_time_as_segment_start_has_them(route_dir):
  """seg N +s from the segment's own start (Segment.start) and route time from the first segment's, across
  segment boundaries; a card quotes its standstill and its go so, its summary row too"""
  import types

  from rlogscan.stopgo import view, where
  r = Route(route_dir)
  starts = [seg.start for seg in r.segments]
  data = types.SimpleNamespace(starts=starts, names=[seg.name for seg in r.segments])
  for g, n in enumerate((11, 12, 13)):
    t = starts[g] + 5.25
    assert where(data, t) == f"seg {n} +5.25 ({t - starts[0]:.2f} s)"
  assert where(data, starts[1] - 1e-6).startswith("seg 11 +")  # just before a start: still the one before
  page, cards = view(Route([ccs.fetch(STOCK_MRCC)]))
  c = cards[1]
  moving = c["stop"]["t1"] - c["stop"]["t0"] + c["stop"]["in_segment"]
  assert c["where"] == f"standstill seg 20 +47.22 ({c['t0']:.2f} s) · moving seg 20 +{moving:.2f} ({moving:.2f} s)"
  assert '"segments":[{"n":20,"t":0.0}]' in page and '"cells":["seg 20 +47.22 (47.22 s)"' in page


def test_stopgo_of_the_radar_alone_holding_and_launching(tmp_path):
  """stock cruise: the radar's own stop bits through the stop, the body latching, the radar's unlatch pulse"""
  from rlogscan.stopgo import describe, find_stops, load
  r = Route([ccs.fetch(STOCK_MRCC)])
  data = load(r)
  stops = find_stops(r, data.series)
  assert [round(s["in_segment"], 2) for s in stops] == [17.16, 47.22]
  stop = stops[1]
  card = describe(stop, data)
  at = {(m.what, m.who): round(m.t - stop["t0"], 2) for m in card["milestones"]}
  car = {("standstill", "car"): 0.0, ("moving", "car"): 9.78, ("1 m/s", "car"): 11.74}
  out = tmp_path / "stopgo.html"
  run("stopgo", ccs.local_path(STOCK_MRCC), "--out", out)
  sentence = carded(out)["cards"][1]["sentence"]
  if not in_dbc("mazda_2017", "EPB.HOLD_STATE", "CRZ_INFO.STOPPING", "CRZ_INFO.RESUME_UNLATCHING"):
    assert at == car and sentence.endswith("stood 9.8 s · launched by stock cruise")  # the car's milestones only
    return
  assert at == car | {("stop bits on", "radar"): -3.65, ("body latched (HOLDING)", "body"): 3.66,
                      ("stop bits off", "radar"): 3.69, ("unlatch pulse (10 frames)", "radar"): 8.67,
                      ("body releasing", "body"): 8.7, ("body idle", "body"): 8.84}
  assert card["launched_by"] == "stock cruise" and card["flags"] == []
  assert sentence.endswith("stood 9.8 s · body held from +3.7 s · launched by stock cruise")


def test_stopgo_reads_the_cameras_close_object_and_the_radars_nearest_track():
  """raw frames no DBC signal covers: the close-object number from the camera's 0x21D bytes, idle as NaN, and the
  nearest radar track within 20 deg and 40 m"""
  from rlogscan.stopgo import Raw, load
  r = Route([ccs.fetch(STOCK_MRCC)])
  data = load(r)
  raw = {k.decoder: v for k, v in data.series.items() if isinstance(k, Raw)}
  t, n = raw["close_object"]
  f = r.segments[0].frames
  sel = (f.address == 0x21D) & (f.src == 2)
  frames = [int(d).to_bytes(8, "little") for d in f.dat[sel].tolist()]
  np.testing.assert_array_equal(t, f.t[sel])
  assert [None if b[0] == 0x7F else b[1] for b in frames] == [None if np.isnan(x) else int(x) for x in n]
  active = [b for b in frames if b[0] != 0x7F]
  assert active and all(b[0] == 0x40 + b[1] and b[2] in (4 * b[1] + 3, 0xFF) for b in active)
  on = t[~np.isnan(n)] - r.segments[0].start
  assert (round(on[0], 2), round(on[-1], 2), sorted(set(n[~np.isnan(n)].astype(int).tolist()))) == (14.21, 16.63,
                                                                                                    [18, 20])
  t, d = raw["nearest_track"]
  assert np.nanmin(d) > 0.3 and np.nanmax(d) < 40 and np.isfinite(d).mean() > 0.5


def test_ccs_list_counts_each_platform(route_dir):
  db = ccs.database()
  s, here = db["MAZDA_CX5_2022"], ccs.downloaded()
  counts = [len(s), len({x.rsplit("/", 1)[0] for x in s}), len({x.split("/")[0] for x in s}), len(here.intersection(s))]
  out = run("ccs", "list", "cx-5", "--markdown").stdout.splitlines()
  assert out[:2] == ["| platform | segments | routes | dongles | downloaded |", "|---|---|---|---|---|"]
  rows = {r.split(" | ")[0].strip("| "): r for r in out[2:]}
  assert set(rows) == {"MAZDA_CX5", "MAZDA_CX5_2022"}  # cx-5 as cx5, any case
  assert rows["MAZDA_CX5_2022"] == "| MAZDA_CX5_2022 | " + " | ".join(map(str, counts)) + " |"
  out = run("ccs", "list", "cx-5").stdout.splitlines()  # aligned: numbers to the right, with separators
  assert out[0].split() == ["platform", "segments", "routes", "dongles", "downloaded"] and set(out[1]) == {"-", " "}
  assert len({len(line) for line in out}) == 1
  assert next(r for r in out if r.startswith("MAZDA_CX5_2022 ")).split() == ["MAZDA_CX5_2022",
                                                                             *(f"{c:,}" for c in counts)]
  assert "no platform of the CCS index matches 'nope'" in run("ccs", "list", "nope", code=1).output


def test_ccs_show_reads_the_downloaded_segments(route_dir):
  from rlogscan.carsegments import stats
  segments = [s for s in ccs.database()["TOYOTA_RAV4_TSS2"] if s.startswith(ROUTE + "/")]
  here = ccs.downloaded().intersection(segments)  # the route's three test segments, and any others fetched
  assert set(SEGMENTS) <= here
  st = [stats(ccs.local_path(s)) for s in here]
  seconds, events, frames = (sum(x[k] for x in st) for k in ("seconds", "events", "frames"))
  size = sum(ccs.sizes(segments).values())
  out = run("ccs", "show", ROUTE, "--routes", "--size", "--markdown").stdout
  assert out.startswith(f"**{ROUTE} (TOYOTA_RAV4_TSS2)**\n\n- index: {len(segments)} segments, 1 route, 1 dongle\n"
                        f"- downloaded: {len(here)} segments")
  assert f"- logged: {seconds:.1f} s, {events} events, {frames} CAN frames" in out
  assert f"- download size: {size / 1e6:.1f} MB" in out
  row = next(line for line in out.splitlines() if line.startswith(f"| {ROUTE} |"))
  assert row.strip("| ").split(" | ")[1:] == ["TOYOTA_RAV4_TSS2", str(len(segments)), str(len(here)), f"{seconds:.1f}",
                                              str(events), str(frames), f"{size / 1e6:.1f} MB"]
  out = run("ccs", "show", ROUTE, "--routes", "--size").stdout.splitlines()
  assert out[0] == f"{ROUTE} (TOYOTA_RAV4_TSS2)"
  assert out[1].split(None, 1) == ["index", f"{len(segments)} segments, 1 route, 1 dongle"]
  assert out[3].split(None, 1)[1].endswith(f", {events:,} events, {frames:,} CAN frames")
  row = next(line for line in out if line.startswith(f"{ROUTE}  "))  # the table row, not the title
  assert row.split() == [ROUTE, "TOYOTA_RAV4_TSS2", str(len(segments)), str(len(here)), f"{seconds:,.1f}",
                         f"{events:,}", f"{frames:,}", f"{size / 1e6:.1f}", "MB"]
  assert run("ccs", "show", "TOYOTA_RAV4_TSS2").stdout.splitlines()[0] == "TOYOTA_RAV4_TSS2"  # a platform as is


def test_ccs_segments_and_download(route_dir):
  route = MAZDA.rsplit("/", 1)[0]
  assert run("ccs", "segments", route).stdout.splitlines() == [MAZDA]
  assert run("ccs", "segments", route, "--present", "--path").stdout.strip() == str(ccs.local_path(MAZDA))
  assert run("ccs", "segments", route, "--missing").stdout == ""
  a = run("ccs", "segments", "MAZDA_CX9_2021", "--n", "3", "--seed", "1").stdout.splitlines()
  assert len(a) == 3 and a == run("ccs", "segments", "MAZDA_CX9_2021", "--n", "3", "--seed", "1").stdout.splitlines()
  assert set(a) <= set(ccs.database()["MAZDA_CX9_2021"])
  assert "give --n" in run("ccs", "segments", route, "--seed", "1", code=2).output
  assert "not both" in run("ccs", "segments", route, "--present", "--missing", code=2).output
  assert "'8a9d' is not a platform" in run("ccs", "segments", "8a9d", code=1).output
  result = run("ccs", "download", route)
  assert "downloading 0 of 1 segments" in result.stderr and "0 downloaded, 1 were already there" in result.stderr


def test_ccs_segments_come_out_in_segment_order():
  """9 before 10, not after it as by name"""
  nine, ten = (f"4c29401091968353/0000007c--1515ec048b/{n}" for n in (9, 10))
  args = ["ccs:MAZDA_CX5_2022", "--segment", ten, "--segment", nine, "--msg", "CRZ_INFO", "--src", 0]
  out = rows(run("dump", *args, "--field", "ACC_ACTIVE"))
  assert list(dict.fromkeys(r["segment"] for r in out)) == [nine, ten]
  assert CarSegments("MAZDA_CX5_2022", segments=[ten, nine]).check("CRZ_INFO", 0).meta["segments"] == [nine, ten]


def test_compare(route_dir):
  mazda = ccs.local_path(MAZDA)
  out = rows(run("compare", mazda, "--msg", "0x361", "--src", 0, *BOTH, "--dbc", "mazda_2017", "--dbc", "mazda_radar"))
  a = Route([mazda], dbc={0: ["mazda_2017", "mazda_radar"]}).msg(0x361, 0, "mazda_2017")
  b = Route([mazda], dbc={0: ["mazda_2017", "mazda_radar"]}).msg(0x361, 0, "mazda_radar")
  assert len(out) == len(a) == len(b)
  assert "mazda_2017:DISTANCE_LEAD" in out[0] and "mazda_radar:DIST_OBJ" in out[0]
  np.testing.assert_allclose([float(r["mazda_radar:DIST_OBJ"]) for r in out], b["DIST_OBJ"])
  out = run("compare", "ccs:MAZDA_CX5_2022", "--segment", MAZDA, "--msg", "0x361", "--src", 0, *BOTH,
            "--dbc", "mazda_2017", "--dbc", "mazda_radar").stdout
  assert "### through mazda_2017\n\n**RADAR_DISTANCE**" in out
  assert "### through mazda_radar\n\n**RADAR_TRACK_361**" in out


def test_errors(route_dir):
  mazda = ccs.local_path(MAZDA)
  assert "Error: no selected DBC defines 'NOPE'" in run("dump", route_dir, "--msg", "NOPE", code=1).output
  assert "by role or by bus, not both" in run("dump", route_dir, "--msg", "X", "--dbc", "0=a", "--dbc", "pt=b",
                                              code=2).output
  assert "are for ccs: targets" in run("dump", route_dir, "--msg", "X", "--n", 3, code=2).output
  assert "give --msg or --event" in run("dump", route_dir, code=2).output
  assert "name the two DBCs" in run("compare", mazda, "--msg", "0x361", "--dbc", "mazda_2017", code=2).output
  result = run("check", mazda, "--msg", "0x361", *BOTH, code=1)
  assert "0x361 is defined differently" in result.stderr and "no segment could be checked: 1 failed" in result.stderr


@pytest.mark.parametrize("args, error", [
  (["dump", "--msg", "X", "--path", "*"], "--path is for --event"),
  (["runs", "--msg", "X", "--field", "Y", "--where", "t > 0"], "--field picks the columns dump writes"),
  (["dump", "--event", "carState", "--field", "vEgo", "--src", "0"], "are for --msg, not --event"),
  (["dump", "--event", "carState", "--field", "vEgo", "--dbc", "mazda_2017"], "are for --msg, not --event"),
])
def test_options_that_do_not_apply_fail(route_dir, args, error):
  """never silently ignored: --field with --msg once printed every signal"""
  assert error in run(args[0], route_dir, *args[1:], code=2).output


def test_raw_and_bits_read_an_address_without_a_dbc(route_dir):
  """frames no DBC defines (the camera's 0x21D on a Mazda): their bytes, and ad hoc signals over them, as the Python
  API gives them; runs over the signals too"""
  mazda = ccs.local_path(MAZDA)
  r = Route([mazda])
  out = rows(run("dump", mazda, "--msg", "0x21d", "--src", 2, "--raw"))
  tab = r.raw(0x21D, 2)
  assert list(out[0]) == ["segment", "t", "src", "length", "data"] and len(out) == len(tab) > 0
  assert [x["data"] for x in out] == tab["data"].tolist()
  out = rows(run("dump", mazda, "--msg", "0x21d", "--src", 2, "--bits", "B0=7|8@0+", "--bits", "W=7|16@0+"))
  tab = r.bits(0x21D, {"B0": "7|8@0+", "W": "7|16@0+"}, 2)
  assert list(out[0]) == ["segment", "t", "src", "B0", "W"]
  np.testing.assert_array_equal([float(x["W"]) for x in out], tab["W"])
  raws = rows(run("dump", mazda, "--msg", "0x21d", "--src", 2, "--raw"))
  assert all(int(x["data"][:2], 16) == int(float(y["B0"])) for x, y in zip(raws, out, strict=True))  # byte 0
  stretches = rows(run("runs", mazda, "--msg", "0x21d", "--src", 2, "--bits", "B0=7|8@0+", "--where", "B0 != 127"))
  assert len(stretches) == len(tab.where("B0 != 127").runs())


@pytest.mark.parametrize("args, error", [
  (["--msg", "CRZ_INFO", "--raw"], "read a message by address"),
  (["--msg", "0x21d", "--raw", "--bits", "B0=7|8@0+"], "--raw or --bits, not both"),
  (["--msg", "0x21d", "--bits", "B0"], "give NAME=START|SIZE@ORDER+"),
  (["--msg", "0x21d", "--bits", "B0=70|8@0+"], "reaches past byte 7"),
  (["--msg", "0x21d", "--raw", "--dbc", "0=mazda_2017"], "--dbc doesn't apply"),
  (["--msg", "0x21d", "--raw", "--field", "X"], "--bits names its own"),
  (["--event", "carState", "--raw"], "are for --msg, not --event"),
  (["--msg", "0x7ff", "--raw"], "no frames at 0x7ff"),
])
def test_raw_and_bits_errors(route_dir, args, error):
  result = CliRunner().invoke(main, ["dump", str(ccs.local_path(MAZDA)), *args])
  assert result.exit_code != 0 and error in result.output, result.output


def test_warnings_are_one_line(tmp_path):
  dbc = tmp_path / "cli_layout.dbc"
  dbc.write_text('BO_ 100 SHORT: 2 XXX\n SG_ OVER : 15|16@0+ (1,0) [0|65535] "" XXX\n')
  result = run("dump", ccs.local_path(MAZDA), "--msg", "SHORT", "--dbc", f"0={dbc}")
  assert "warning: DBC cli_layout: SHORT.OVER reaches byte 2 of the 2-byte message\n" in result.stderr
  assert "_load_source" not in result.stderr and result.stdout.startswith("segment,t,src,OVER")


def test_quiet_silences_the_layout_warning(tmp_path, monkeypatch):
  monkeypatch.setenv("RLOGSCAN_QUIET", "")  # recorded, so removed after: --quiet sets it for the process
  dbc = tmp_path / "cli_quiet.dbc"
  dbc.write_text('BO_ 100 SHORT: 2 XXX\n SG_ OVER : 15|16@0+ (1,0) [0|65535] "" XXX\n\n')
  result = run("--quiet", "dump", ccs.local_path(MAZDA), "--msg", "SHORT", "--dbc", f"0={dbc}")
  assert "warning" not in result.stderr and result.stdout.startswith("segment,t,src,OVER")
