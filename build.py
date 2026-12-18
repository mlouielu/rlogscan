#!/usr/bin/env python3
"""Build rlogscan/_rlog_capnp.so (csrc/rlog_capnp.cc) against the capnproto that openpilot vendors (the venv package
capnproto) and cereal's generated C++ (openpilot/cereal/gen/cpp, from scons). The generated headers must match that
capnproto's version, as they do in an openpilot build. The hash of the generated C++ is compiled in, so the reader
can tell when cereal has changed since.

  OPENPILOT_ROOT=... <openpilot venv>/bin/python build.py [--cxx clang++]

The compiler needs a writable TMPDIR (in the sandbox: TMPDIR=<scratch dir>).
"""
import argparse
import subprocess
import sys
from pathlib import Path

from rlogscan import env

HERE = Path(__file__).resolve().parent
OUT = HERE / "rlogscan" / "_rlog_capnp.so"


def main():
  ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
  ap.add_argument("--cxx", default="g++")
  args = ap.parse_args()
  try:
    import capnproto
  except ImportError:
    sys.exit("the capnproto package (openpilot's venv) is missing: run this with openpilot's venv python")
  gen = env.cereal_gen()
  sources = [HERE / "csrc" / "rlog_capnp.cc"] + [p for p in env.cereal_sources() if p.suffix == ".c++"]
  missing = [str(p) for p in [*sources, *env.cereal_sources()] if not p.exists()]
  if missing:
    sys.exit(f"missing (build openpilot's cereal with scons first): {missing}")
  cereal_hash = env.cereal_hash()
  cmd = [args.cxx, "-O2", "-std=c++17", "-fPIC", "-shared", "-w", f'-DRLOGSCAN_CEREAL_HASH="{cereal_hash}"',
         *map(str, sources), f"-I{capnproto.INCLUDE_DIR}", f"-I{gen}", f"-L{capnproto.LIB_DIR}", "-lcapnp", "-lkj",
         "-lpthread", "-o", str(OUT)]
  print(" ".join(cmd))
  subprocess.run(cmd, check=True)
  print(f"built {OUT} (cereal {cereal_hash[:12]})")


if __name__ == "__main__":
  main()
