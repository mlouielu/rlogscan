"""rlogscan command line.

  rlogscan info      where the openpilot checkout is, and whether the reader's build matches its cereal
"""
import click

from rlogscan import __version__, env


@click.group()
@click.version_option(__version__, prog_name="rlogscan")
def main():
  """openpilot rlogs at scale"""


@main.command()
def info():
  """the openpilot checkout and the reader build"""
  click.echo(f"rlogscan {__version__}")
  try:
    root = env.openpilot_root()
  except RuntimeError as e:
    click.echo(f"openpilot: {e}")
    raise SystemExit(1) from None
  click.echo(f"openpilot: {root} ({env.git_commit(root) or 'no git'})")
  click.echo(f"opendbc:   {env.opendbc_root()} ({env.git_commit(env.opendbc_root()) or 'no git'})")
  click.echo(f"cereal:    {env.cereal_hash()[:12]} ({env.cereal_gen()})")
  try:
    from rlogscan import reader
  except ImportError as e:
    click.echo(f"reader:    {e}")
    raise SystemExit(1) from None
  stale = reader.cereal_stale()
  click.echo(f"reader:    {reader.LIB} (cereal {reader.BUILT_CEREAL_HASH[:12]}){': ' + stale if stale else ''}")
  if stale:
    raise SystemExit(1)


if __name__ == "__main__":
  main()
