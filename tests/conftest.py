"""Test data: public commaCarSegments segments only, fetched once into the CCS cache (rlogscan.ccs). LogReader, the
correctness reference, comes from the openpilot checkout; it needs a pycapnp that loads cereal (see README)."""
import sys

import pytest

from rlogscan import ccs, env

# two platforms, two brands; both have src 128 / 130 echoes of openpilot's frames
SEGMENTS = [
  "8a9dac95d24c4e8d/2025-04-15--07-27-00/2",   # MAZDA_CX5_2022
  "4abab22322be1c0a/2025-06-08--15-31-05/12",  # TOYOTA_RAV4_TSS2
]


def _logreader():
  root = str(env.openpilot_root())
  if root not in sys.path:
    sys.path.append(root)
  from openpilot.tools.lib.logreader import LogReader
  return LogReader


@pytest.fixture(scope="session", params=SEGMENTS)
def segment(request):
  """(rlog path, the messages as LogReader reads them)"""
  path = ccs.fetch(request.param)
  return path, list(_logreader()(str(path)))
