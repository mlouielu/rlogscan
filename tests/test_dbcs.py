"""DBC selection from carParams, the overrides, and the recorded sources, on CCS segments."""
import hashlib
from pathlib import Path

import pytest

from rlogscan import env
from rlogscan.dbcs import port_buses, select, source
from rlogscan.reader import Log


def _radar(platform: str) -> list[str]:
  """the port's radar DBC, which some opendbc versions give a platform and others don't"""
  env.use_openpilot()
  from opendbc.car import Bus
  from opendbc.car.values import PLATFORMS
  radar = PLATFORMS[platform].config.dbc_dict.get(Bus.radar)
  return [radar] if radar else []


# what each test segment's port reads, by bus
EXPECT = {
  "MAZDA_CX5_2022": ("MAZDA CX-5 2022", {0: ["mazda_2017", *_radar("MAZDA_CX5_2022")], 2: ["mazda_2017"]}),
  "TOYOTA_RAV4_TSS2": ("TOYOTA RAV4 HYBRID 2019", {0: ["toyota_nodsu_pt_generated"], 1: ["toyota_tss2_adas"],
                                                   2: ["toyota_nodsu_pt_generated"]}),
}

LAYOUT_TEST_DBC = 'BO_ 100 SHORT: 8 XXX\n SG_ FITS : 7|8@0+ (1,0) [0|255] "" XXX\n'


@pytest.fixture(scope="module")
def log(segment):
  return Log(segment.path)


def names(sel):
  return {bus: [s.name for s in sources] for bus, sources in sel.buses.items()}


def test_from_carparams(segment, log):
  fingerprint, expect = EXPECT[segment.platform]
  sel = select(log)
  assert (sel.fingerprint, sel.platform) == (fingerprint, segment.platform)  # old names migrate
  assert names(sel) == expect
  assert all(s.why.startswith(f"carParams {segment.platform} ") for v in sel.buses.values() for s in v)
  assert sel.opendbc_commit == env.opendbc_commit() == env.git_commit(env.opendbc_root())


def test_echoes_take_the_echoed_bus(segment, log):
  sel = select(log)
  for bus, sources in sel.buses.items():
    assert sel.for_src(128 + bus) == sources
    assert sel.for_src(192 + bus) == sources
  assert sel.for_src(7) == []


def test_role_override_keeps_the_other_roles(segment, log, tmp_path):
  findings = tmp_path / "findings.dbc"
  findings.write_text(LAYOUT_TEST_DBC)
  _, expect = EXPECT[segment.platform]
  sel = select(log, dbc={"pt": str(findings)})
  pt = names(select(log))[0][0]
  for bus, sources in sel.buses.items():
    assert [s.name for s in sources] == [str(findings) if n == pt else n for n in expect[bus]]
    assert all(s.why == "override pt" for s in sources if s.name == str(findings))


def test_bus_override_ignores_carparams(tmp_path):
  sel = select(Log(raw=b""), dbc={2: "mazda_2017", 0: ["mazda_2017", "mazda_radar"]})
  assert names(sel) == {0: ["mazda_2017", "mazda_radar"], 2: ["mazda_2017"]}
  assert sel.buses[2][0].why == "override bus 2" and sel.platform is None


@pytest.mark.parametrize("dbc, error", [
  (None, ValueError),            # no carParams and no override
  ({"pt": "mazda_2017"}, ValueError),
  ("mazda_2017", TypeError),     # a bare name says no role
  ({"pt": "mazda_2017", 0: "mazda_2017"}, TypeError),
])
def test_without_carparams_or_with_bad_overrides_fails(dbc, error):
  with pytest.raises(error):
    select(Log(raw=b""), dbc=dbc)


def test_unknown_role_fails(log):
  with pytest.raises(ValueError, match="no role"):
    select(log, dbc={"notARole": "mazda_2017"})


def test_sources_hash_the_dbc_text(tmp_path):
  path = tmp_path / "findings.dbc"
  path.write_text(LAYOUT_TEST_DBC)
  s = source(str(path), "override pt")
  assert (s.file, s.sha256) == (str(path), hashlib.sha256(LAYOUT_TEST_DBC.encode()).hexdigest())
  env.use_openpilot()
  from opendbc import DBC_PATH, get_generated_dbcs
  s = source("mazda_2017", "x")
  assert s.sha256 == hashlib.sha256((Path(DBC_PATH) / "mazda_2017.dbc").read_bytes()).hexdigest()
  s = source("toyota_nodsu_pt_generated", "x")
  assert s.file == "generated:toyota_nodsu_pt_generated"
  assert s.sha256 == hashlib.sha256(get_generated_dbcs()["toyota_nodsu_pt_generated"].encode()).hexdigest()
  with pytest.raises(FileNotFoundError):
    source("not_a_dbc", "x")


def test_every_platform_has_a_layout():
  """every port in this opendbc answers where it reads its DBCs, so selection works for any CCS platform"""
  env.use_openpilot()
  from opendbc.car.values import PLATFORMS
  for platform in PLATFORMS:
    parsers, _ = port_buses(platform)
    if platform != "MOCK":
      assert parsers, platform
