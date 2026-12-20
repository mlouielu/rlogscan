"""Test data: public commaCarSegments segments only, fetched once into the CCS cache (rlogscan.ccs). LogReader, the
correctness reference, comes from the openpilot checkout; it needs a pycapnp that loads cereal (see README)."""
from pathlib import Path
from typing import NamedTuple

import pytest

from rlogscan import ccs, env

# two platforms, two brands; both have src 128 / 130 echoes of openpilot's frames
SEGMENTS = {
  "MAZDA_CX5_2022": "8a9dac95d24c4e8d/2025-04-15--07-27-00/2",
  "TOYOTA_RAV4_TSS2": "4abab22322be1c0a/2025-06-08--15-31-05/12",
}


class Segment(NamedTuple):
  platform: str
  path: Path
  msgs: list  # as LogReader reads them


def _logreader():
  env.use_openpilot()
  from openpilot.tools.lib.logreader import LogReader
  return LogReader


def in_dbc(dbc: str, *signals: str) -> bool:
  """whether the checkout's DBC defines each MESSAGE.SIGNAL: forks add signals upstream opendbc lacks, and the tests
  of what they decode check the rest where they are missing"""
  from rlogscan.decode import load_dbc
  msgs = load_dbc(dbc).name_to_msg
  return all(m in msgs and s in msgs[m].sigs for m, s in (x.split(".") for x in signals))


@pytest.fixture(scope="session", params=list(SEGMENTS))
def segment(request) -> Segment:
  path = ccs.fetch(SEGMENTS[request.param])
  return Segment(request.param, path, list(_logreader()(str(path))))
