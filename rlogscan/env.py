"""The openpilot checkout rlogscan reads against: OPENPILOT_ROOT, else the nearest parent of this repo that is one.

From it: cereal's generated C++ (compiled into the reader), opendbc_repo (DBCs and parsers), openpilot's tools/lib.
cereal_hash() fingerprints the generated C++ so a reader built from another schema is noticed.
"""
import hashlib
import os
import subprocess
import sys
from functools import cache
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CSRC = Path(__file__).resolve().parent / "csrc"  # the reader's C++ source, shipped in the package
# the generated sources the reader compiles in, and the hash covers
CEREAL_SCHEMAS = ("log", "car", "custom", "deprecated")


def _is_openpilot(p: Path) -> bool:
  return (p / "openpilot" / "cereal" / "log.capnp").is_file() and (p / "opendbc_repo" / "opendbc").is_dir()


@cache
def openpilot_root() -> Path:
  env = os.environ.get("OPENPILOT_ROOT")
  if env:
    p = Path(env).expanduser().resolve()
    if not _is_openpilot(p):
      raise RuntimeError(f"OPENPILOT_ROOT={env} is not an openpilot checkout (no openpilot/cereal or opendbc_repo)")
    return p
  for p in REPO.parents:
    if _is_openpilot(p):
      return p
  raise RuntimeError(f"no openpilot checkout above {REPO}: set OPENPILOT_ROOT")


def cereal_gen() -> Path:
  return openpilot_root() / "openpilot" / "cereal" / "gen" / "cpp"


def opendbc_root() -> Path:
  return openpilot_root() / "opendbc_repo"


def use_openpilot() -> None:
  """make the checkout's `openpilot` and `opendbc` packages importable (appended, so installed ones win)"""
  for p in (str(openpilot_root()), str(opendbc_root())):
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
