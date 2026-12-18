"""The CCS index and downloads."""
import json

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
