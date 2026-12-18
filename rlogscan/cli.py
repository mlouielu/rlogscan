"""rlogscan command line.

  rlogscan info      where the openpilot checkout is, and whether the reader's build matches its cereal
"""
import argparse
import sys

from rlogscan import __version__, env


def info(_args) -> int:
  print(f"rlogscan {__version__}")
  try:
    root = env.openpilot_root()
  except RuntimeError as e:
    print(f"openpilot: {e}")
    return 1
  print(f"openpilot: {root} ({env.git_commit(root) or 'no git'})")
  print(f"opendbc:   {env.opendbc_root()} ({env.git_commit(env.opendbc_root()) or 'no git'})")
  print(f"cereal:    {env.cereal_hash()[:12]} ({env.cereal_gen()})")
  try:
    from rlogscan import reader
  except ImportError as e:
    print(f"reader:    {e}")
    return 1
  stale = reader.cereal_stale()
  print(f"reader:    {reader.LIB} (cereal {reader.BUILT_CEREAL_HASH[:12]}){': ' + stale if stale else ''}")
  return 1 if stale else 0


def main(argv=None) -> int:
  ap = argparse.ArgumentParser(prog="rlogscan", description="openpilot rlogs at scale")
  sub = ap.add_subparsers(dest="command", required=True)
  sub.add_parser("info", help="the openpilot checkout and the reader build").set_defaults(func=info)
  args = ap.parse_args(argv)
  return args.func(args)


if __name__ == "__main__":
  sys.exit(main())
