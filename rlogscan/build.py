"""Build the reader, rlogscan/_rlog_capnp.so (csrc/rlog_capnp.cc), against the capnproto that openpilot vendors (the
comma-deps-capnproto package) and cereal's generated C++ (openpilot/cereal/gen/cpp). The hashes of the generated C++
and of csrc/ are compiled in, so the reader can tell when either has changed since.

  rlogscan build [--cxx clang++] [--gen-cereal]

A checkout that hasn't been built has no generated C++: it is generated first with capnproto's capnpc, as openpilot's
scons does (--gen-cereal regenerates it anyway). The reader is written next to the old one and renamed over it, so a
process still using the old one keeps it.
"""
import os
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


def build(cxx: str = "g++", regen: bool = False, echo=print) -> str:
  """the reader, built; the hash of the cereal C++ it was built from. RuntimeError when it can't be"""
  try:
    import capnproto
  except ImportError:
    raise RuntimeError("the capnproto package (comma-deps-capnproto) is missing: run uv sync") from None
  source = env.REPO / "csrc" / "rlog_capnp.cc"
  if not source.exists():
    raise RuntimeError(f"no {source}: building needs a checkout of rlogscan")
  if regen or not all(p.exists() for p in env.cereal_sources()):
    gen_cereal(capnproto, echo)
  sources = [source] + [p for p in env.cereal_sources() if p.suffix == ".c++"]
  cereal_hash, source_hash = env.cereal_hash(), env.reader_source_hash()
  tmp = OUT.with_name(f".{OUT.name}.{os.getpid()}")
  cmd = [cxx, "-O2", "-std=c++17", "-fPIC", "-shared", "-w", f'-DRLOGSCAN_CEREAL_HASH="{cereal_hash}"',
         f'-DRLOGSCAN_SOURCE_HASH="{source_hash}"', *map(str, sources), f"-I{capnproto.INCLUDE_DIR}",
         f"-I{env.cereal_gen()}", f"-L{capnproto.LIB_DIR}", "-lcapnp", "-lkj", "-lpthread", "-o", str(tmp)]
  echo(" ".join(cmd))
  try:
    subprocess.run(cmd, check=True)
    os.replace(tmp, OUT)
  finally:
    tmp.unlink(missing_ok=True)
  return cereal_hash
