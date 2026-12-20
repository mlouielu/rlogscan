"""bench/vs_logreader.py on one CCS segment: it runs, and LogReader and rlogscan agree on every task."""
import subprocess
import sys
from pathlib import Path

from conftest import SEGMENTS

from rlogscan import ccs

BENCH = Path(__file__).resolve().parent.parent / "bench" / "vs_logreader.py"


def test_bench_agrees_with_logreader():
  path = ccs.fetch(SEGMENTS["MAZDA_CX5_2022"])
  out = subprocess.run([sys.executable, "-W", "ignore", str(BENCH), str(path)], capture_output=True, text=True,
                       check=True).stdout
  rows = [line for line in out.splitlines() if line.startswith(("| `", "| every"))]
  assert len(rows) == 4, out
  assert all(row.endswith("| 1 of 1 segments |") for row in rows[:3]), out
  assert out.startswith("1 segments") and "through mazda_2017, bus 0" in out
