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

The index is checked against Hugging Face at most once a day (refresh=True: now). What costs a request or a read
is cached under <root>/.cache/rlogscan: the download sizes, and (carsegments.cached_stats) each downloaded log's
stats.

Nothing goes to huggingface_hub's default ~/.cache/huggingface: unless HF_HOME is set, it is set to
<root>/.cache/huggingface before huggingface_hub is first imported (its file cache, partial downloads and the Xet
transfer logs then live there). A token for a private fork comes from HF_TOKEN then, not ~/.cache/huggingface/token.
"""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import cache
from pathlib import Path

from rlogscan import env

REPO = os.environ.get("RLOGSCAN_CCS_REPO", "commaai/commaCarSegments")
WORKERS = 8  # more parallel downloads get rate-limited (HTTP 429)
INDEX_MAX_AGE = 24 * 3600  # seconds a checked database.json is used before asking Hugging Face again
PATHS_PER_REQUEST = 500  # a file listing request of 1000 paths is refused (HTTP 413)


def cache_root(root=None) -> Path:
  """where CCS segments are (or go): root, else RLOGSCAN_CCS. ValueError when neither is set"""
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


def _cache_file(name: str, root=None) -> Path:
  return cache_root(root) / ".cache" / "rlogscan" / name


def load_cache(name: str, root=None) -> dict:
  """a JSON cache under <root>/.cache/rlogscan; empty when missing or unreadable"""
  try:
    return json.loads(_cache_file(name, root).read_text())
  except (OSError, ValueError):
    return {}


def save_cache(name: str, data: dict, root=None):
  """written whole and renamed into place, so a reader never sees half of it"""
  path = _cache_file(name, root)
  path.parent.mkdir(parents=True, exist_ok=True)
  tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
  tmp.write_text(json.dumps(data))
  tmp.replace(path)


def _index(root=None, refresh=False) -> Path:
  """database.json: the local copy while it was checked against Hugging Face within INDEX_MAX_AGE, else checked
  (and fetched when changed) now"""
  path = cache_root(root) / "database.json"
  if not refresh and path.is_file() and time.time() - path.stat().st_mtime < INDEX_MAX_AGE:
    return path
  path = _hf_download("database.json", root)
  path.touch()  # checked now: an unchanged file keeps its old time otherwise
  return path


@cache
def database(root=None, refresh=False) -> dict[str, list[str]]:
  """every platform's segments, under the platform's current name: old names (opendbc's MIGRATION) are merged in.
  The index is asked of Hugging Face at most once in INDEX_MAX_AGE, or now with refresh"""
  env.use_openpilot()
  from opendbc.car.fingerprints import MIGRATION
  with open(_index(root, refresh)) as f:
    raw = json.load(f)
  merged: dict[str, list[str]] = {}
  for platform, entries in raw.items():
    # entries are "dongle/route/segment/s", the selector naming the log
    merged.setdefault(MIGRATION.get(platform, platform), []).extend(e.removesuffix("/s") for e in entries)
  return {platform: list(dict.fromkeys(segments)) for platform, segments in merged.items()}


def select(names, root=None, refresh=False) -> dict[str, str]:
  """{segment: platform} for the names, in the index's order: a platform takes all its segments; a dongle, a
  dongle/route or a dongle/route/segment takes the index's segments under it (a segment filed under two platforms
  counts for the first). A name that matches nothing is a KeyError"""
  db = database(root, refresh)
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


def sizes(segments, root=None, file="rlog.zst", refresh=False) -> dict[str, int]:
  """each segment's file size in bytes from the dataset's file listing, nothing downloaded; a segment whose file
  isn't in the dataset is left out. Sizes once listed are kept in the cache, asked again only with refresh"""
  name = f"sizes-{file}.json"
  known = {} if refresh else load_cache(name, root)
  segments = list(segments)
  todo = [s for s in segments if s not in known]
  if todo:
    _hf_home(root)
    from huggingface_hub import HfApi
    api = HfApi()
    for i in range(0, len(todo), PATHS_PER_REQUEST):
      paths = [f"segments/{s}/{file}" for s in todo[i:i + PATHS_PER_REQUEST]]
      for info in api.get_paths_info(REPO, paths, repo_type="dataset"):
        known[info.path.removeprefix("segments/").removesuffix(f"/{file}")] = info.size
    save_cache(name, known, root)
  return {s: known[s] for s in segments if s in known}


def local_path(segment: str, root=None, file="rlog.zst") -> Path:
  """where a segment's file is, or would be once downloaded"""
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
