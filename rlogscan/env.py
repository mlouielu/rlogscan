"""The openpilot rlogscan reads against: a checkout (OPENPILOT_ROOT, set_openpilot, else the nearest parent of this
repo that is one), or what the PyPI wheel bundles from an openpilot release.

From a checkout: cereal's generated C++ (compiled into the reader by rlogscan build), opendbc_repo (DBCs and car
ports) and openpilot's tools/lib. Without one, opendbc is the wheel's bundled copy (_vendor/), the one the release its
prebuilt reader was compiled against pins. cereal_hash() fingerprints the generated C++ so a reader built from another
schema is noticed.
"""
import hashlib
import json
import os
import subprocess
import sys
from functools import cache
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CSRC = Path(__file__).resolve().parent / "csrc"  # the reader's C++ source, shipped in the package
VENDOR = Path(__file__).resolve().parent / "_vendor"  # opendbc as the wheel bundles it, with opendbc.json saying whose
# the generated sources the reader compiles in, and the hash covers
CEREAL_SCHEMAS = ("log", "car", "custom", "deprecated")
NO_OPENDBC = ("decoding CAN needs opendbc, which this install doesn't bundle: set OPENPILOT_ROOT to an openpilot "
              "checkout, or call rlogscan.set_openpilot(path)")


def _is_openpilot(p: Path) -> bool:
  return (p / "openpilot" / "cereal" / "log.capnp").is_file() and (p / "opendbc_repo" / "opendbc").is_dir()


@cache
def openpilot_root() -> Path:
  """the openpilot checkout: OPENPILOT_ROOT, else the nearest parent of this repo that is one. RuntimeError when
  there is none"""
  env = os.environ.get("OPENPILOT_ROOT")
  if env:
    p = Path(env).expanduser().resolve()
    if not _is_openpilot(p):
      raise RuntimeError(f"OPENPILOT_ROOT={env} is not an openpilot checkout (no openpilot/cereal or opendbc_repo)")
    return p
  for p in REPO.parents:
    if _is_openpilot(p):
      return p
  raise RuntimeError("no openpilot checkout: set OPENPILOT_ROOT, or call rlogscan.set_openpilot(path)")


def checkout() -> Path | None:
  """the openpilot checkout, or None when there is none. An OPENPILOT_ROOT that isn't one is an error, never a quiet
  fallback to the bundled opendbc"""
  if os.environ.get("OPENPILOT_ROOT"):
    return openpilot_root()
  try:
    return openpilot_root()
  except RuntimeError:
    return None


def set_openpilot(path) -> Path:
  """read against this openpilot checkout, as OPENPILOT_ROOT does: its opendbc (a fork's DBCs and car ports) and its
  cereal for rlogscan build. Call it before the first decode: opendbc is imported once per process"""
  p = Path(path).expanduser().resolve()
  if not _is_openpilot(p):
    raise ValueError(f"{path} is not an openpilot checkout (no openpilot/cereal or opendbc_repo)")
  os.environ["OPENPILOT_ROOT"] = str(p)
  openpilot_root.cache_clear()
  return p


def bundled() -> dict | None:
  """what the wheel bundles: {"openpilot": its version, "opendbc": the commit}, or None when it bundles nothing"""
  try:
    return json.loads((VENDOR / "opendbc.json").read_text())
  except OSError:
    return None


def cereal_gen() -> Path:
  return openpilot_root() / "openpilot" / "cereal" / "gen" / "cpp"


def opendbc_root() -> Path:
  """where opendbc is imported from: the checkout's opendbc_repo, else the wheel's bundled copy"""
  if (root := checkout()) is not None:
    return root / "opendbc_repo"
  if bundled() is not None:
    return VENDOR
  raise RuntimeError(NO_OPENDBC)


def opendbc_commit() -> str | None:
  """the commit of the opendbc in use: the checkout's HEAD, or the bundled one's"""
  if checkout() is not None:
    return git_commit(opendbc_root())
  return (bundled() or {}).get("opendbc")


def use_openpilot() -> None:
  """make opendbc importable, the checkout's or else the bundled one, and the checkout's `openpilot` package when
  there is one (appended, so installed ones win)"""
  paths = [str(root) for root in [checkout()] if root is not None] + [str(opendbc_root())]
  for p in paths:
    if p not in sys.path:
      sys.path.append(p)


def cereal_sources() -> list[Path]:
  gen = cereal_gen()
  return [gen / f"{s}.capnp{ext}" for s in CEREAL_SCHEMAS for ext in (".h", ".c++")]


def cereal_hash() -> str:
  """sha256 over the generated headers and sources, names included"""
  h = hashlib.sha256()
  for p in cereal_sources():
    h.update(p.name.encode() + b"\0")
    h.update(p.read_bytes())
  return h.hexdigest()


def reader_source_hash() -> str:
  """sha256 over the reader's C++ sources (rlogscan/csrc/), names included"""
  sources = sorted(CSRC.glob("*.[ch]*"))
  h = hashlib.sha256()
  for p in sources:
    h.update(p.name.encode() + b"\0")
    h.update(p.read_bytes())
  return h.hexdigest()


def describe(repo: Path) -> str:
  """the checkout's version as git describes it: its tag (v1.0), or the tag and commits since, or a commit"""
  try:
    out = subprocess.run(["git", "-C", str(repo), "describe", "--tags", "--always"], capture_output=True, text=True,
                         check=True)
  except (OSError, subprocess.CalledProcessError):
    return "unknown"
  return out.stdout.strip()


@cache
def git_commit(repo: Path) -> str | None:
  """HEAD of the repo, once per process: the opendbc code a process runs is what it imported, whatever the checkout
  moves to later"""
  try:
    out = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
  except (OSError, subprocess.CalledProcessError):
    return None
  return out.stdout.strip()
