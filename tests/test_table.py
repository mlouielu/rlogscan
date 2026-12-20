"""Table: where and runs, on made-up rows."""
import numpy as np
import pytest

from rlogscan.table import Table, concat


def route_rows():
  """two segments starting at t 100 and 160; the flag is set in rows 1-2, 4, and 6-7 (which spans the segments)"""
  return Table({
    "t": np.array([100.0, 101, 102, 103, 104, 159, 160, 161]),
    "segment": np.array([0, 0, 0, 0, 0, 0, 1, 1]),
    "_row": np.arange(8),
    "FLAG": np.array([0, 1, 1, 0, 1, 0, 1, 1]),
    "SPEED": np.array([0.0, 5, 6, 7, 8, 9, 10, 11]),
  }, {"segments": ["a/b/0", "a/b/1"], "segment_starts": [99.0, 160.0]})


def test_where_keeps_rows_and_meta():
  tab = route_rows().where("(FLAG == 1) & (SPEED > 5)")
  np.testing.assert_array_equal(tab["t"], [102, 104, 160, 161])
  np.testing.assert_array_equal(tab["_row"], [2, 4, 6, 7])
  assert tab.meta["segments"] == ["a/b/0", "a/b/1"]
  assert len(route_rows().where("np.abs(SPEED - 6) < 1.5")) == 3


def test_runs():
  runs = route_rows().where("FLAG == 1").runs()
  np.testing.assert_array_equal(runs["segment"], [0, 0, 1])  # a segment boundary splits a run
  np.testing.assert_array_equal(runs["start"], [101, 104, 160])
  np.testing.assert_array_equal(runs["end"], [102, 104, 161])
  np.testing.assert_array_equal(runs["duration"], [1, 0, 1])
  np.testing.assert_array_equal(runs["rows"], [2, 1, 2])
  np.testing.assert_array_equal(runs["start_in_segment"], [2, 5, 0])


def test_runs_split_by_src():
  tab = Table({"t": np.array([1.0, 2, 1, 2]), "segment": np.zeros(4, int), "_row": np.arange(4),
               "src": np.array([0, 0, 128, 128])})
  runs = tab.runs()
  np.testing.assert_array_equal(runs["src"], [0, 128])
  np.testing.assert_array_equal(runs["rows"], [2, 2])
  assert "start_in_segment" not in runs  # no segment_starts in meta


def test_runs_of_nothing():
  runs = route_rows().where("FLAG == 7").runs()
  assert len(runs) == 0 and "start" in runs


@pytest.mark.parametrize("expr", ["SPEED", "FLAG[:2] == 1", "__import__('os')"])
def test_where_needs_a_condition_on_every_row(expr):
  with pytest.raises((ValueError, NameError)):
    route_rows().where(expr)


def test_runs_needs_route_columns():
  with pytest.raises(ValueError, match="needs the columns"):
    Table({"t": np.zeros(2)}).runs()


def camera_rows():
  """another message of the same two segments: frames at 100.5, 102.5 and 159.9 in the first, 161 in the second"""
  return Table({
    "t": np.array([100.5, 102.5, 159.9, 161.0]),
    "segment": np.array([0, 0, 0, 1]),
    "src": np.full(4, 2),
    "_row": np.arange(4),
    "FAULT": np.array([0.0, 1, 1, 0]),
    "checksum_ok": np.ones(4, bool),
  }, {"segments": ["a/b/0", "a/b/1"], "message": "CAM"})


def test_asof_takes_the_latest_of_the_same_segment():
  tab = route_rows().asof(camera_rows())
  # t 100 is before the first; 160 is after 159.9, but in the next segment, whose first is at 161
  np.testing.assert_array_equal(tab["FAULT"], [np.nan, 0, 0, 1, 1, 1, np.nan, 0])
  np.testing.assert_allclose(tab["CAM_age"], [np.nan, 0.5, 1.5, 0.5, 1.5, 56.5, np.nan, 0])  # 159: before 159.9
  assert "checksum_ok" not in tab and tab.names[:5] == route_rows().names  # its own columns, after these
  fresh = route_rows().asof(camera_rows(), ["FAULT"], max_age=1.0)
  np.testing.assert_array_equal(fresh["FAULT"], [np.nan, 0, np.nan, 1, np.nan, np.nan, np.nan, 0])
  assert fresh.where("FAULT == 1")["t"].tolist() == [103]


def test_asof_names_and_refusals():
  cam = camera_rows()
  assert "cam_FAULT" in route_rows().asof(cam, prefix="cam_") and "cam_CAM_age" in route_rows().asof(cam, prefix="cam_")
  with pytest.raises(ValueError, match="give a prefix"):
    route_rows().asof(cam).asof(cam)
  with pytest.raises(KeyError, match="no column"):
    route_rows().asof(cam, ["NOPE"])
  both = Table({k: np.concatenate([cam[k], cam[k]]) for k in cam.names} | {"src": np.array([2] * 4 + [0] * 4)},
               cam.meta)
  with pytest.raises(ValueError, match="several src"):
    route_rows().asof(both)
  with pytest.raises(ValueError, match="same segments"):
    route_rows().asof(Table(cam.columns, cam.meta | {"segments": ["x/y/0"]}))


def test_concat():
  a, b = route_rows(), route_rows()
  assert len(concat([a, b])) == 16
  with pytest.raises(ValueError, match="different columns"):
    concat([a, Table({"t": np.zeros(1)})])
  with pytest.raises(ValueError, match="different lengths"):
    Table({"t": np.zeros(2), "x": np.zeros(3)})
