"""commaCarSegments (CCS): the public segment index and cached downloads, through openpilot's
tools/lib/comma_car_segments.py (index database.json on Hugging Face, platform name migration, LFS download URLs).

  database()                                       {platform: ["dongle/route/segment", ...]}
  fetch("8a9dac95d24c4e8d/2025-04-15--07-27-00/2") the local rlog.zst, downloaded once

The cache has the CCS repo's own layout, <root>/segments/<dongle>/<route>/<segment>/rlog.zst, so an existing local
copy of it works as root. root: the argument, else RLOGSCAN_CCS, else ~/.cache/rlogscan/ccs.
"""
import os
import sys
from functools import cache
from pathlib import Path

from rlogscan import env


def _ccs():
  root = str(env.openpilot_root())
  if root not in sys.path:
    sys.path.append(root)
  from openpilot.tools.lib import comma_car_segments
  return comma_car_segments


def cache_root(root=None) -> Path:
  return Path(root or os.environ.get("RLOGSCAN_CCS") or Path.home() / ".cache" / "rlogscan" / "ccs").expanduser()


@cache
def database() -> dict[str, list[str]]:
  return _ccs().get_comma_car_segments_database()


def local_path(segment: str, root=None, file="rlog.zst") -> Path:
  dongle, route, seg = segment.split("/")
  return cache_root(root) / "segments" / dongle / route / seg / file


def fetch(segment: str, root=None, file="rlog.zst") -> Path:
  """the segment's file, downloaded unless already present; a partial download resumes"""
  import requests
  path = local_path(segment, root, file)
  if path.exists():
    return path
  dongle, route, seg = segment.split("/")
  url = _ccs().get_url(f"{dongle}/{route}", seg, file)
  path.parent.mkdir(parents=True, exist_ok=True)
  part = path.with_name(path.name + ".part")
  have = part.stat().st_size if part.exists() else 0
  headers = {"Range": f"bytes={have}-"} if have else {}
  with requests.get(url, headers=headers, stream=True, timeout=60) as r:
    r.raise_for_status()
    mode = "ab" if have and r.status_code == 206 else "wb"
    with open(part, mode) as f:
      f.writelines(r.iter_content(1 << 20))
  part.rename(path)
  return path
