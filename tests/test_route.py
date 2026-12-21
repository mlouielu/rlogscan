"""Route: segment discovery, msg through each segment's selection, event, and runs, on CCS segments."""
import numpy as np
import pytest

from rlogscan import ccs, env
from rlogscan.dbcs import car_params
from rlogscan.decode import dbc_text, decode, load_dbc, value_names
from rlogscan.reader import ALL, Log
from rlogscan.route import Route, segment_key
from rlogscan.table import concat

ROUTE = "4abab22322be1c0a/2025-06-08--15-31-05"  # TOYOTA_RAV4_TSS2, three consecutive CCS segments
SEGMENTS = [f"{ROUTE}/{n}" for n in (11, 12, 13)]
MAZDA = "8a9dac95d24c4e8d/2025-04-15--07-27-00/2"
PT = "toyota_nodsu_pt_generated"


@pytest.fixture(scope="module")
def route():
  _, failed = ccs.download(SEGMENTS)
  assert not failed
  return Route(ccs.cache_root() / "segments" / ROUTE)


def test_finds_ccs_layout_segments_in_order(route):
  assert [s.name for s in route.segments] == SEGMENTS


def test_segment_key_orders_by_number():
  names = ["d/r/11", "d/r/2", "d/q/30", "00000001--abcdef0123--10", "00000001--abcdef0123--9"]
  assert sorted(names, key=segment_key) == ["00000001--abcdef0123--9", "00000001--abcdef0123--10", "d/q/30", "d/r/2",
                                            "d/r/11"]


def test_finds_device_layout_segments_in_numeric_order(route, tmp_path):
  for n, seg in zip((2, 10, 9), route.segments, strict=True):
    d = tmp_path / f"00000001--abcdef0123--{n}"
    d.mkdir()
    (d / "rlog.zst").symlink_to(seg.path)
  (tmp_path / "00000001--abcdef0123--x").mkdir()  # not a segment
  r = Route(tmp_path / "00000001--abcdef0123")
  assert [s.name for s in r.segments] == [f"00000001--abcdef0123--{n}" for n in (2, 9, 10)]
  assert len(Route([route.segments[0].path])) == 1
  with pytest.raises(FileNotFoundError):
    Route(tmp_path / "00000099--ffffffffff")


def test_msg_is_each_segments_decode(route):
  tab = route.msg("STEER_TORQUE_SENSOR", src=0)
  dbc = load_dbc(PT)
  parts = [decode(Log(s.path).can(), dbc, "STEER_TORQUE_SENSOR", 0) for s in route.segments]
  for k in parts[0]:
    np.testing.assert_array_equal(tab[k], np.concatenate([p[k] for p in parts]), err_msg=k)
  np.testing.assert_array_equal(tab["segment"], np.concatenate([np.full(len(p["t"]), i) for i, p in enumerate(parts)]))
  assert (tab["src"] == 0).all() and (tab["_row"] == np.arange(len(tab))).all()
  assert len(tab) > 1000 and tab["checksum_ok"].all()


def test_msg_meta_records_its_sources(route):
  meta = route.msg("STEER_TORQUE_SENSOR", src=0).meta
  assert meta["segments"] == SEGMENTS and meta["message"] == "STEER_TORQUE_SENSOR"
  assert [d["name"] for d in meta["dbc"]] == [PT] and meta["dbc"][0]["why"] == "carParams TOYOTA_RAV4_TSS2 pt"
  assert meta["platforms"] == ["TOYOTA_RAV4_TSS2"] and meta["opendbc_commit"] and meta["cereal"]
  assert meta["segment_starts"] == [Log(s.path).span()[0] for s in route.segments]


def test_msg_on_every_src_includes_the_echoes(route):
  tab = route.msg("STEERING_LKA")
  # the stock camera's on bus 2, and openpilot's own as its sent echo, 128 + bus 0
  assert set(np.unique(tab["src"]).tolist()) == {2, 128}
  for seg in range(len(route)):  # segment by segment, src by src, in time order
    rows = tab["segment"] == seg
    src, t = tab["src"][rows], tab["t"][rows]
    assert (np.diff(src.astype(int)) >= 0).all()
    for s in np.unique(src):
      assert (np.diff(t[src == s]) >= 0).all()


def test_runs_over_a_route(route):
  tab = route.msg("STEERING_LKA")
  runs = tab.where("t > 0").runs()  # every row: one run per (segment, src)
  pairs = {(int(g), int(s)) for g, s in zip(tab["segment"], tab["src"], strict=True)}
  assert len(runs) == len(pairs) and runs["rows"].sum() == len(tab)
  assert (runs["start_in_segment"] >= 0).all() and (runs["start_in_segment"] < 60).all()


def test_an_address_two_dbcs_define_differently_needs_dbc():
  r = Route([ccs.fetch(MAZDA)], dbc={0: ["mazda_2017", "mazda_radar"]})  # the radar DBC too, selected or not
  with pytest.raises(ValueError, match=r"0x361 is defined differently by several DBCs "
                                       r"\(RADAR_DISTANCE in mazda_2017, RADAR_TRACK_361 in mazda_radar\)"):
    r.msg(0x361, src=0)
  tab = r.msg(0x361, src=0, dbc="mazda_radar")
  msg = load_dbc("mazda_radar").addr_to_msg[0x361]
  assert tab.meta["message"] == "RADAR_TRACK_361" and set(msg.sigs) <= set(tab.names)
  assert [d["name"] for d in tab.meta["dbc"]] == ["mazda_radar"]


def test_a_placeholder_definition_gives_way():
  """mazda_radar lists CRZ_INFO without signals; mazda_2017 defines it"""
  assert not load_dbc("mazda_radar").name_to_msg["CRZ_INFO"].sigs
  tab = Route([ccs.fetch(MAZDA)]).msg("CRZ_INFO", src=0)
  assert [d["name"] for d in tab.meta["dbc"]] == ["mazda_2017"]
  assert set(load_dbc("mazda_2017").name_to_msg["CRZ_INFO"].sigs) <= set(tab.names) and len(tab) > 0


def test_identical_definitions_decode_once(route, tmp_path):
  copy = tmp_path / "pt_copy.dbc"
  env.use_openpilot()
  from opendbc import get_generated_dbcs
  copy.write_text(get_generated_dbcs()[PT])
  only = Route([route.segments[0].path], dbc={0: [PT]}).msg("STEER_TORQUE_SENSOR", src=0)
  both = Route([route.segments[0].path], dbc={0: [PT, str(copy)]}).msg("STEER_TORQUE_SENSOR", src=0)
  assert len(both) == len(only) and both.meta["also_defined_in"] == [str(copy)]
  np.testing.assert_array_equal(both["STEER_TORQUE_DRIVER"], only["STEER_TORQUE_DRIVER"])


def test_a_dbc_edited_after_selection_is_decoded_and_recorded_as_edited(route, tmp_path):
  env.use_openpilot()
  from opendbc import get_generated_dbcs
  path = tmp_path / "pt.dbc"
  text = get_generated_dbcs()[PT]
  path.write_text(text)
  r = Route([route.segments[0].path], dbc={0: [str(path)]})
  before = r.msg("STEER_TORQUE_SENSOR", src=0)  # the segment's selection is made, and kept, here
  scaled = text.replace(" SG_ STEER_TORQUE_DRIVER : 15|16@0- (1,0)", " SG_ STEER_TORQUE_DRIVER : 15|16@0- (2,0)")
  assert scaled != text
  path.write_text(scaled)
  after = r.msg("STEER_TORQUE_SENSOR", src=0)
  np.testing.assert_array_equal(after["STEER_TORQUE_DRIVER"], 2 * before["STEER_TORQUE_DRIVER"])
  assert after.meta["dbc"][0]["sha256"] != before.meta["dbc"][0]["sha256"]


@pytest.fixture(scope="module")
def without_carparams(route, tmp_path_factory):
  """a device-layout route of two CCS segments, the second with its carParams taken out: as a drive's last, short
  segment that ends before its first carParams"""
  import zstandard
  env.use_openpilot()
  from openpilot.tools.lib.logreader import LogReader
  base = tmp_path_factory.mktemp("route") / "00000001--abcdef0123"
  for n, seg in enumerate(route.segments[:2]):
    d = base.parent / f"{base.name}--{n}"
    d.mkdir()
    if n == 0:
      (d / "rlog.zst").symlink_to(seg.path)
      continue
    raw = b"".join(m.as_builder().to_bytes() for m in LogReader(str(seg.path)) if m.which() != "carParams")
    (d / "rlog.zst").write_bytes(zstandard.ZstdCompressor().compress(raw))
  return base


def test_a_segment_without_carparams_borrows_its_neighbours(route, without_carparams):
  r = Route(without_carparams)
  assert car_params(Log(r.segments[1].path)) is None
  sel = r.segments[1].selection
  assert (sel.platform, sel.car_params_from) == ("TOYOTA_RAV4_TSS2", "00000001--abcdef0123--0")
  assert sel.buses[0][0].why == f"carParams TOYOTA_RAV4_TSS2 pt (of {sel.car_params_from})"
  assert r.segments[0].selection.car_params_from is None
  tab = r.msg("STEER_TORQUE_SENSOR", src=0)
  own = route.msg("STEER_TORQUE_SENSOR", src=0)
  for k in ("t", "STEER_TORQUE_DRIVER", "segment"):
    np.testing.assert_array_equal(tab[k], own[k][own["segment"] < 2], err_msg=k)


def test_a_lone_segment_without_carparams_needs_dbc(without_carparams):
  path = without_carparams.parent / f"{without_carparams.name}--1" / "rlog.zst"
  with pytest.raises(ValueError, match="no carParams in the log: override the DBCs by bus \\(--dbc 0=mazda_2017"):
    Route([path]).msg("STEER_TORQUE_SENSOR", src=0)
  assert len(Route([path], dbc={0: [PT]}).msg("STEER_TORQUE_SENSOR", src=0)) > 0


def test_asof_joins_another_message_of_the_route():
  r = Route([ccs.fetch(MAZDA)])
  crz, cam = r.msg("CRZ_CTRL", src=0), r.msg("CAM_LANEINFO", src=2)
  tab = crz.asof(cam, ["LINE_VISIBLE"], max_age=0.6)
  i = np.searchsorted(cam["t"], crz["t"], side="right") - 1
  fresh = (i >= 0) & (crz["t"] - cam["t"][np.maximum(i, 0)] <= 0.6)
  assert fresh.mean() > 0.9
  np.testing.assert_array_equal(tab["LINE_VISIBLE"][fresh], cam["LINE_VISIBLE"][i[fresh]])
  assert np.isnan(tab["LINE_VISIBLE"][~fresh]).all() and (tab["CAM_LANEINFO_age"][fresh] <= 0.6).all()


def test_unknown_message_fails(route):
  with pytest.raises(KeyError):
    route.msg("NOT_A_MESSAGE")


def test_event(route):
  tab = route.event("pandaStates", ["voltage", "safetyModel"], path=[ALL])
  per_segment = []
  for i, s in enumerate(route.segments):
    t, a = Log(s.path).get("pandaStates", ["voltage", "safetyModel"], path=[ALL])
    per_segment.append({"t": t, "segment": np.full(len(t), i), "voltage": a[:, 0], "safetyModel": a[:, 1]})
  for k, v in concat_dicts(per_segment).items():
    np.testing.assert_array_equal(tab[k], v, err_msg=k)
  assert tab.meta["event"] == "pandaStates" and len(concat([tab, tab])) == 2 * len(tab)


def concat_dicts(dicts):
  return {k: np.concatenate([d[k] for d in dicts]) for k in dicts[0]}


def test_raw_and_bits_are_by_address_and_need_frames():
  r = Route([ccs.fetch(MAZDA)])
  with pytest.raises(TypeError, match="by address, not a name"):
    r.raw("CAM_TSR_OBJECT")
  with pytest.raises(KeyError, match="no frames at 0x7ff"):
    r.bits(0x7FF, {"B0": "7|8@0+"})
  tab = r.bits(0x21D, {"B0": "7|8@0+"})  # every src it is on: the camera's, and openpilot's echo of it
  assert set(np.unique(tab["src"]).tolist()) == {2, 128} and tab.meta["message"] == "0x21d" and tab.meta["dbc"] == []


def as_dict(dbc_name, names):
  """messages of an opendbc DBC as an inline DBC dict: each signal in --bits notation, and their value names"""
  dbc, values = load_dbc(dbc_name), value_names(dbc_name)
  out = {}
  for name in names:
    m = dbc.name_to_msg[name]
    sign = {n: "-" if s.is_signed else "+" for n, s in m.sigs.items()}
    sigs = {n: f"{s.start_bit}|{s.size}@{int(s.is_little_endian)}{sign[n]} ({s.factor!r},{s.offset!r})"
            for n, s in m.sigs.items()}
    out[name] = {"address": m.address, "size": m.size, "signals": sigs,
                 "values": {n: v for (a, n), v in values.items() if a == m.address}}
  return out


def test_a_dbc_given_as_text_or_a_dict_decodes_as_the_file_does():
  """inline DBCs: the car's own DBC as text (the same sha256 as the file), and its messages as a dict, with value
  names; each decoded as the file decodes"""
  r = Route([ccs.fetch(MAZDA)])
  names = ["ENGINE_DATA", "WHEEL_SPEEDS", "CRZ_CTRL", "STEER"]
  text = dbc_text("mazda_2017")[2].decode()
  by_text = Route([ccs.fetch(MAZDA)], dbc={"pt": text})
  by_dict = Route([ccs.fetch(MAZDA)], dbc={"pt": as_dict("mazda_2017", names)})
  for name in names:
    want = r.msg(name, src=0)
    for other in (by_text, by_dict):
      got = other.msg(name, src=0)
      for k in want.names:
        np.testing.assert_array_equal(got[k], want[k], err_msg=f"{name}.{k}")
  sha256 = [t.msg("ENGINE_DATA", src=0).meta["dbc"][0]["sha256"] for t in (by_text, r)]
  assert sha256[0] == sha256[1]  # the same text as the file
  source = by_dict.msg("CRZ_CTRL", src=0).meta["dbc"][0]
  assert source["name"].startswith("inline_") and source["file"].startswith("inline:")
  assert source["why"] == "override pt"
  crz = load_dbc("mazda_2017").name_to_msg["CRZ_CTRL"].address
  assert value_names(source["file"]) == {k: v for k, v in value_names("mazda_2017").items() if k[0] == crz}


def test_a_dict_dbc_defines_what_no_dbc_does():
  cam = {"CAM_TSR_OBJECT": {"address": 0x21D, "signals": {"N": "15|8@0+"}}}
  r = Route([ccs.fetch(MAZDA)], dbc={2: cam})  # by bus: one dict, or a list of them
  tab = r.msg("CAM_TSR_OBJECT", src=2)
  np.testing.assert_array_equal(tab["N"], Route([ccs.fetch(MAZDA)]).bits(0x21D, {"N": "15|8@0+"}, 2)["N"])


@pytest.mark.parametrize("dbc, error", [
  ({"X": {"signals": {"A": "7|8@0+"}}}, "a message is NAME"),
  ({"X": {"address": 1}}, "give its signals"),
  ({"X": {"address": 1, "signals": {"A": "7|8"}}}, "X.A=7|8: give NAME=START|SIZE@ORDER+"),
])
def test_a_bad_dict_dbc_fails(dbc, error):
  with pytest.raises(ValueError, match=error.replace("|", r"\|")):
    Route([ccs.fetch(MAZDA)], dbc={"pt": dbc}).msg("X")
