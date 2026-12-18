"""commaCarSegments (CCS): the public segment index and cached downloads from the Hugging Face dataset
commaai/commaCarSegments (RLOGSCAN_CCS_REPO for a fork), through huggingface_hub.

  database()                                       {platform: ["dongle/route/segment", ...]}
  fetch("8a9dac95d24c4e8d/2025-04-15--07-27-00/2") the local rlog.zst, downloaded once
  download(database()["MAZDA_CX5_2022"][:200])     many in parallel: ({segment: path}, {segment: error})

root, where the segments go, must be given: the argument, else RLOGSCAN_CCS; there is no default. It has the dataset's
own layout, <root>/segments/<dongle>/<route>/<segment>/rlog.zst, so an existing local copy of it works as root; a
file already there is used without asking Hugging Face. An interrupted download resumes.

Nothing goes to huggingface_hub's default ~/.cache/huggingface: unless HF_HOME is set, it is set to
<root>/.cache/huggingface before huggingface_hub is first imported (its file cache, partial downloads and the Xet
transfer logs then live there). A token for a private fork comes from HF_TOKEN then, not ~/.cache/huggingface/token.
"""
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import cache
from pathlib import Path

from rlogscan import env

REPO = os.environ.get("RLOGSCAN_CCS_REPO", "commaai/commaCarSegments")
WORKERS = 8  # more parallel downloads get rate-limited (HTTP 429)


def cache_root(root=None) -> Path:
  r = root or os.environ.get("RLOGSCAN_CCS")
  if not r:
    raise ValueError("no CCS download path: pass root= or set RLOGSCAN_CCS")
  return Path(r).expanduser()


def _hf_download(filename: str, root=None) -> Path:
  r = cache_root(root)
  hf_home = r / ".cache" / "huggingface"
  os.environ.setdefault("HF_HOME", str(hf_home))  # read once, when huggingface_hub is first imported
  from huggingface_hub import hf_hub_download
  # cache_dir: where it looks for an already downloaded copy first; under this root even when HF_HOME was set
  return Path(hf_hub_download(repo_id=REPO, filename=filename, repo_type="dataset", local_dir=r,
                              cache_dir=hf_home / "hub"))


@cache
def database(root=None) -> dict[str, list[str]]:
  """every platform's segments, under the platform's current name: old names (opendbc's MIGRATION) are merged in"""
  env.use_openpilot()
  from opendbc.car.fingerprints import MIGRATION
  with open(_hf_download("database.json", root)) as f:
    raw = json.load(f)
  merged: dict[str, list[str]] = {}
  for platform, entries in raw.items():
    # entries are "dongle/route/segment/s", the selector naming the log
    merged.setdefault(MIGRATION.get(platform, platform), []).extend(e.removesuffix("/s") for e in entries)
  return {platform: list(dict.fromkeys(segments)) for platform, segments in merged.items()}


def local_path(segment: str, root=None, file="rlog.zst") -> Path:
  dongle, route, seg = segment.split("/")
  return cache_root(root) / "segments" / dongle / route / seg / file


def fetch(segment: str, root=None, file="rlog.zst") -> Path:
  """the segment's file, downloaded unless already present"""
  path = local_path(segment, root, file)
  if path.exists():
    return path
  return _hf_download(f"segments/{segment}/{file}", root)


def download(segments, root=None, file="rlog.zst", workers=WORKERS) -> tuple[dict[str, Path], dict[str, str]]:
  """fetch many in parallel: the paths, and the error of each that failed (run again to retry only those)"""
  paths, failed = {}, {}
  with ThreadPoolExecutor(max_workers=workers) as pool:
    futures = {pool.submit(fetch, s, root, file): s for s in segments}
    for future in as_completed(futures):
      segment = futures[future]
      try:
        paths[segment] = future.result()
      except Exception as e:  # noqa: BLE001 - reported per segment, the others go on
        failed[segment] = f"{type(e).__name__}: {e}"
  return paths, failed
