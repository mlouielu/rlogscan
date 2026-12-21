"""Build the reader, rlogscan/_rlog_capnp.so (rlogscan/csrc/rlog_capnp.cc), against the capnproto that openpilot
vendors (the comma-deps-capnproto package) and cereal's generated C++ (openpilot/cereal/gen/cpp). Compiled in: the
hashes of the generated C++ and of csrc/, so the reader can tell when either has changed since, and the openpilot it was
built against, as git describes it.

  rlogscan build [--cxx clang++] [--gen-cereal]

The PyPI wheels include a prebuilt reader, compiled against an openpilot release (shipped=True). It reads logs of
any version: a checkout's newer cereal is a reason to rebuild only when its new fields are wanted.

A checkout that hasn't been built has no generated C++: it is generated first with capnproto's capnpc, as openpilot's
scons does (--gen-cereal regenerates it anyway). The reader is written next to the old one and renamed over it, so a
process still using the old one keeps it.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

from rlogscan import env

OUT = Path(__file__).resolve().parent / "_rlog_capnp.so"


def gen_cereal(capnproto, echo=print):
  """cereal's schemas and opendbc's car.capnp to C++ in cereal_gen(), as openpilot/cereal/SConscript compiles them"""
  root = env.openpilot_root()
  cereal, car = root / "openpilot" / "cereal", root / "opendbc_repo" / "opendbc" / "car"
  schemas = [cereal / f"{s}.capnp" for s in ("log", "deprecated", "custom")] + [car / "car.capnp"]
  env.cereal_gen().mkdir(parents=True, exist_ok=True)
  # capnp finds its c++ plugin on PATH; imports only from the package's include dir (capnp/c++.capnp) and opendbc
  cmd = [str(Path(capnproto.BIN_DIR) / "capnp"), "compile", "--no-standard-import",
         f"--import-path={capnproto.INCLUDE_DIR}", f"--import-path={car}", f"--src-prefix={cereal}",
         f"--src-prefix={car}", *map(str, schemas), f"-oc++:{env.cereal_gen()}"]
  echo(" ".join(cmd))
  subprocess.run(cmd, check=True, env={**os.environ, "PATH": f"{capnproto.BIN_DIR}:{os.environ.get('PATH', '')}"})


def bundle_opendbc(echo=print) -> Path:
  """the checkout's opendbc into _vendor/, for the PyPI wheel: its Python and DBCs, without its tests or the safety
  firmware's C, with its license, and opendbc.json saying which openpilot and opendbc commit it is"""
  src = env.openpilot_root() / "opendbc_repo"
  dst = env.VENDOR / "opendbc"
  shutil.rmtree(env.VENDOR, ignore_errors=True)
  def skip(_, names):
    return [n for n in names
            if n in ("tests", "__pycache__", "testing.py") or n.endswith((".h", ".c", ".cc", ".o", ".so"))]

  shutil.copytree(src / "opendbc", dst, ignore=skip)
  shutil.copy(src / "LICENSE", dst / "LICENSE")
  made = {"openpilot": env.describe(env.openpilot_root()), "opendbc": env.git_commit(src)}
  (env.VENDOR / "opendbc.json").write_text(json.dumps(made) + "\n")
  echo(f"bundled {dst}: openpilot {made['openpilot']}'s opendbc, {(made['opendbc'] or 'unknown')[:12]}")
  return dst


def build(cxx: str = "g++", regen: bool = False, echo=print, shipped: bool = False) -> str:
  """the reader, built; the hash of the cereal C++ it was built from. RuntimeError when it can't be. shipped: the
  prebuilt reader for the PyPI wheel, with the checkout's opendbc bundled beside it"""
  try:
    import capnproto
  except ImportError:
    raise RuntimeError("the capnproto package (comma-deps-capnproto) is missing: run uv sync") from None
  source = env.CSRC / "rlog_capnp.cc"
  if regen or not all(p.exists() for p in env.cereal_sources()):
    gen_cereal(capnproto, echo)
  sources = [source] + [p for p in env.cereal_sources() if p.suffix == ".c++"]
  cereal_hash, source_hash = env.cereal_hash(), env.reader_source_hash()
  built_from = env.describe(env.openpilot_root())
  tmp = OUT.with_name(f".{OUT.name}.{os.getpid()}")
  cmd = [cxx, "-O2", "-std=c++17", "-fPIC", "-shared", "-w", f'-DRLOGSCAN_CEREAL_HASH="{cereal_hash}"',
         f'-DRLOGSCAN_SOURCE_HASH="{source_hash}"', f'-DRLOGSCAN_BUILT_FROM="{built_from}"',
         f"-DRLOGSCAN_SHIPPED={int(shipped)}", *map(str, sources), f"-I{capnproto.INCLUDE_DIR}",
         f"-I{env.cereal_gen()}", f"-L{capnproto.LIB_DIR}", "-lcapnp", "-lkj", "-lpthread", "-o", str(tmp)]
  echo(" ".join(cmd))
  try:
    subprocess.run(cmd, check=True)
    os.replace(tmp, OUT)
  finally:
    tmp.unlink(missing_ok=True)
  if shipped:
    bundle_opendbc(echo)
  return cereal_hash
