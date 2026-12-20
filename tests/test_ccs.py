"""The CCS index and downloads."""
import json
import os
import time

import pytest

from rlogscan import ccs


def test_database_merges_old_platform_names():
  db = ccs.database()
  raw = json.loads((ccs.cache_root() / "database.json").read_text())
  assert "MAZDA CX-5 2022" in raw and "MAZDA CX-5 2022" not in db  # migrated to MAZDA_CX5_2022, not overwriting it
  expect = {e.removesuffix("/s") for e in raw["MAZDA_CX5_2022"] + raw["MAZDA CX-5 2022"]}
  assert set(db["MAZDA_CX5_2022"]) == expect
  for segments in db.values():
    assert len(segments) == len(set(segments))
    assert all(len(s.split("/")) == 3 and not s.endswith("/s") for s in segments)


MAZDA = "8a9dac95d24c4e8d/2025-04-15--07-27-00/2"


def test_select_by_platform_dongle_route_and_segment():
  db = ccs.database()
  assert list(ccs.select(["MAZDA_CX9_2021"])) == db["MAZDA_CX9_2021"]
  dongle = ccs.select(["8a9dac95d24c4e8d"])
  assert MAZDA in dongle and set(dongle.values()) == {"MAZDA_CX5_2022"}
  assert set(dongle) == {s for s in db["MAZDA_CX5_2022"] if s.startswith("8a9dac95d24c4e8d/")}
  assert ccs.select(["8a9dac95d24c4e8d/2025-04-15--07-27-00"]) == {MAZDA: "MAZDA_CX5_2022"}
  assert ccs.select([MAZDA, MAZDA + "/"]) == {MAZDA: "MAZDA_CX5_2022"}  # each once
  for partial in ("8a9d", "8a9dac95d24c4e8d/2025-04-15", f"{MAZDA}0"):  # whole steps only
    with pytest.raises(KeyError, match="not a platform, dongle, route or segment"):
      ccs.select([partial])


def test_sizes_are_the_files_downloaded():
  path = ccs.fetch(MAZDA)
  assert ccs.sizes([MAZDA, "0123456789abcdef/00000001--0123456789/3"]) == {MAZDA: path.stat().st_size}


def test_sizes_are_listed_in_requests_the_hub_takes_and_kept(tmp_path, monkeypatch):
  from huggingface_hub import HfApi
  segments = ccs.database()["MAZDA_CX5_2022"][:2 * ccs.PATHS_PER_REQUEST + 1]
  listed = ccs.sizes(segments, root=tmp_path)
  assert list(listed) == segments and all(b > 0 for b in listed.values())

  def refused(*args, **kwargs):
    raise AssertionError("asked Hugging Face again")
  monkeypatch.setattr(HfApi, "get_paths_info", refused)
  assert ccs.sizes(segments[:3], root=tmp_path) == {s: listed[s] for s in segments[:3]}
  with pytest.raises(AssertionError, match="asked Hugging Face again"):
    ccs.sizes(segments[:3], root=tmp_path, refresh=True)


def test_the_index_is_asked_for_once_a_day(tmp_path, monkeypatch):
  index = tmp_path / "database.json"
  index.write_text(json.dumps({"MAZDA CX-5 2022": [MAZDA + "/s"]}))
  asked = []

  def hub(filename, root=None):
    asked.append(filename)
    return index
  monkeypatch.setattr(ccs, "_hf_download", hub)
  ccs.database.cache_clear()
  try:
    assert ccs.database(tmp_path) == {"MAZDA_CX5_2022": [MAZDA]} and asked == []  # fresh: no request
    ccs.database.cache_clear()
    os.utime(index, (0, 0))
    ccs.database(tmp_path)
    assert asked == ["database.json"] and time.time() - index.stat().st_mtime < 60  # stale: checked, and marked so
    ccs.database.cache_clear()
    ccs.database(tmp_path)
    assert asked == ["database.json"]
    ccs.database(tmp_path, refresh=True)
    assert asked == ["database.json"] * 2
  finally:
    ccs.database.cache_clear()


def test_downloaded_are_the_segments_whose_file_is_there(tmp_path):
  for s in ("a/r1/0", "a/r1/1", "b/r2/3"):
    (tmp_path / "segments" / s).mkdir(parents=True)
  for s in ("a/r1/0", "b/r2/3"):
    (tmp_path / "segments" / s / "rlog.zst").write_bytes(b"")
  assert ccs.downloaded(tmp_path) == {"a/r1/0", "b/r2/3"}


def _no_network(filename, root=None):
  raise AssertionError(f"asked Hugging Face for {filename}")


def test_fetch_uses_a_local_copy_without_the_network(tmp_path, monkeypatch):
  monkeypatch.setattr(ccs, "_hf_download", _no_network)
  path = tmp_path / "segments" / "0123456789abcdef" / "00000001--0123456789" / "3" / "rlog.zst"
  path.parent.mkdir(parents=True)
  path.write_bytes(b"")
  assert ccs.fetch("0123456789abcdef/00000001--0123456789/3", root=tmp_path) == path


def test_download_reports_each_failure(tmp_path, monkeypatch):
  def fake(filename, root=None):
    if "bad" in filename:
      raise OSError("404")
    return tmp_path / filename
  monkeypatch.setattr(ccs, "_hf_download", fake)
  paths, failed = ccs.download(["ok/route/1", "bad/route/2", "ok/route/3"], root=tmp_path)
  assert set(paths) == {"ok/route/1", "ok/route/3"}
  assert paths["ok/route/1"] == tmp_path / "segments/ok/route/1/rlog.zst"
  assert failed == {"bad/route/2": "OSError: 404"}


def test_download_path_is_required(tmp_path, monkeypatch):
  monkeypatch.delenv("RLOGSCAN_CCS", raising=False)
  with pytest.raises(ValueError, match="no CCS download path"):
    ccs.cache_root()
  assert ccs.cache_root(tmp_path) == tmp_path
  monkeypatch.setenv("RLOGSCAN_CCS", str(tmp_path / "env"))
  assert ccs.cache_root() == tmp_path / "env"


def test_segment_names_are_dongle_route_segment():
  with pytest.raises(ValueError):
    ccs.local_path("dongle/route")
