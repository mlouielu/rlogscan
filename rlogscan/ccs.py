"""commaCarSegments (CCS): the public segment index and cached downloads from the Hugging Face dataset
commaai/commaCarSegments (RLOGSCAN_CCS_REPO for a fork), through huggingface_hub.

  database()                                       {platform: ["dongle/route/segment", ...]}
  select(["MAZDA_CX9_2021", "8a9dac95d24c4e8d"])   {segment: platform} of platforms, dongles, routes, segments
  fetch("8a9dac95d24c4e8d/2025-04-15--07-27-00/2") the local rlog.zst, downloaded once
  download(database()["MAZDA_CX5_2022"][:200])     many in parallel: ({segment: path}, {segment: error})
  downloaded()                                     the segments already under root
  sizes(database()["MAZDA_CX9_2021"])              {segment: bytes}, from the dataset's listing, nothing downloaded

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
PATHS_PER_REQUEST = 500  # a file listing request of 1000 paths is refused (HTTP 413)


def cache_root(root=None) -> Path:
  r = root or os.environ.get("RLOGSCAN_CCS")
  if not r:
    raise ValueError("no CCS download path: pass root= or set RLOGSCAN_CCS")
  return Path(r).expanduser()


def _hf_home(root=None) -> Path:
  hf_home = cache_root(root) / ".cache" / "huggingface"
  os.environ.setdefault("HF_HOME", str(hf_home))  # read once, when huggingface_hub is first imported
  return hf_home


def _hf_download(filename: str, root=None) -> Path:
  hf_home = _hf_home(root)
  from huggingface_hub import hf_hub_download
  # cache_dir: where it looks for an already downloaded copy first; under this root even when HF_HOME was set
  return Path(hf_hub_download(repo_id=REPO, filename=filename, repo_type="dataset", local_dir=cache_root(root),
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


def select(names, root=None) -> dict[str, str]:
  """{segment: platform} for the names, in the index's order: a platform takes all its segments; a dongle, a
  dongle/route or a dongle/route/segment takes the index's segments under it (a segment filed under two platforms
  counts for the first). A name that matches nothing is a KeyError"""
  db = database(root)
  platform_of: dict[str, str] = {}
  for platform, segments in db.items():
    for s in segments:
      platform_of.setdefault(s, platform)
  out: dict[str, str] = {}
  for name in names:
    if name in db:
      hits = db[name]
    else:
      prefix = name.strip("/")
      hits = [s for s in platform_of if s == prefix or s.startswith(prefix + "/")]
    if not hits:
      raise KeyError(f"{name!r} is not a platform, dongle, route or segment of the CCS index")
    for s in hits:
      out.setdefault(s, platform_of[s])
  return out


def downloaded(root=None, file="rlog.zst") -> set[str]:
  """the segments whose file is under root"""
  base = cache_root(root) / "segments"
  return {p.parent.relative_to(base).as_posix() for p in base.glob(f"*/*/*/{file}") if p.is_file()}


def sizes(segments, root=None, file="rlog.zst") -> dict[str, int]:
  """each segment's file size in bytes from the dataset's file listing, nothing downloaded; a segment whose file
  isn't in the dataset is left out"""
  _hf_home(root)
  from huggingface_hub import HfApi
  api, segments, out = HfApi(), list(segments), {}
  for i in range(0, len(segments), PATHS_PER_REQUEST):
    paths = [f"segments/{s}/{file}" for s in segments[i:i + PATHS_PER_REQUEST]]
    for info in api.get_paths_info(REPO, paths, repo_type="dataset"):
      out[info.path.removeprefix("segments/").removesuffix(f"/{file}")] = info.size
  return out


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
