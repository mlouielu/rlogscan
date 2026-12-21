"""rlogscan command line.

  rlogscan info                                   the openpilot checkout, and whether the reader's build matches it
  rlogscan build [--gen-cereal] [--cxx clang++]   the reader, against that checkout: after cereal or csrc/ changes
  rlogscan dump    TARGET --msg CRZ_INFO [--src 0] [--where "STOPPING == 1"] [--field ACCEL_CMD ...]
  rlogscan dump    TARGET --event carState --field vEgo --field aEgo
  rlogscan dump    TARGET --msg 0x21d --src 2 --raw                 # bytes in hex, no DBC; or --bits 'B1=15|8@0+'
  rlogscan runs    TARGET --msg CRZ_INFO --where "STOPPING == 1"
  rlogscan check   TARGET --msg CRZ_INFO [--src 0]
  rlogscan check   TARGET --msg CRZ_CTRL --src 0 --with CAM_LANEINFO@2:LAS_FAULT --max-age 0.6 --where "LAS_FAULT == 1"
  rlogscan compare TARGET --msg 0x361 --dbc mazda_2017 --dbc mazda_radar
  rlogscan plot    TARGET --msg CRZ_CTRL@0:CRZ_ACTIVE --msg ENGINE_DATA:SPEED --event carState:vEgo --out t.html
  rlogscan stopgo  ROUTE --out stops.html [--after 25]   a card per stop: who held, who asked to go, each link
                                                  timed, and who has a cruise engaged up to --after s past the go
  rlogscan ccs list [cx5]                         the CCS platforms: segments, routes, dongles, downloaded
  rlogscan ccs show MAZDA_CX9_2021 [--routes] [--size]   what a platform, dongle, route or segment holds
  rlogscan ccs segments 8a9dac95d24c4e8d [--present | --missing] [--path]   names, one per line
  rlogscan ccs download MAZDA_CX9_2021 [--n 20 --seed 0]   fetch those not there yet

TARGET is a route (<dir>/<route> for <route>--<n>/rlog.zst, a CCS route directory, or one rlog) or
ccs:PLATFORM[,PLATFORM], downloaded into --root (or RLOGSCAN_CCS), all of it, --n of it (--seed to sample), or the
--segment names given; the segments missing from --root are downloaded first, and said so on stderr, unless
--no-download reads only those there. --msg is a name or an address (0x361). --dbc role=path or bus=name overrides DBCs
(repeatable; a bus's names in order); a bare --dbc name picks one of the selected DBCs, as compare's two do.

dump, runs and a route's compare write CSV (--out, else stdout), segments by name, a CCS target's segment by
segment; check and a CCS compare write Markdown; plot writes an HTML timeline of one route. A segment that fails is
reported on stderr, the others go on.
"""
import contextlib
import csv
import functools
import os
import sys
import warnings

import click
import numpy as np

from rlogscan import __version__, env

META_COLUMNS = ("segment", "_row")


@click.group()
@click.version_option(__version__, prog_name="rlogscan")
@click.option("-q", "--quiet", is_flag=True, help="no warnings of DBC layout problems (as RLOGSCAN_QUIET=1)")
def main(quiet):
  """openpilot rlogs at scale"""
  warnings.showwarning = _warning
  if quiet:
    os.environ["RLOGSCAN_QUIET"] = "1"


def _warning(message, category, filename, lineno, file=None, line=None):
  """a warning as one line on stderr, without the source line Python would quote"""
  click.echo(f"warning: {message}", err=True)


@main.command()
def info():
  """the reader build, the openpilot checkout, and whether the reader is up to date with it"""
  click.echo(f"rlogscan {__version__}")
  try:
    with warnings.catch_warnings():  # its out-of-date warning: said below
      warnings.simplefilter("ignore")
      from rlogscan import reader
  except ImportError as e:
    click.echo(f"reader:    {e}")
    raise SystemExit(1) from None
  kind = "prebuilt, from the PyPI wheel" if reader.SHIPPED else "built here"
  click.echo(f"reader:    {reader.LIB}")
  click.echo(f"           {kind}, against openpilot {reader.BUILT_FROM}: cereal {reader.BUILT_CEREAL_HASH[:12]}, "
             f"source {reader.BUILT_SOURCE_HASH[:12]}")
  try:
    root = env.checkout()
  except RuntimeError as e:  # an OPENPILOT_ROOT that isn't a checkout
    click.echo(f"openpilot: {e}")
    raise SystemExit(1) from None
  if root is not None:
    click.echo(f"openpilot: {root} ({env.describe(root)})")
    click.echo(f"opendbc:   {env.opendbc_root()} ({env.opendbc_commit() or 'no git'})")
    try:
      click.echo(f"cereal:    {env.cereal_hash()[:12]} ({env.cereal_gen()})")
    except OSError:
      click.echo(f"cereal:    not generated in {env.cereal_gen()}")
  elif (bundle := env.bundled()) is not None:
    click.echo("openpilot: no checkout (OPENPILOT_ROOT for a fork's or a newer openpilot's opendbc)")
    click.echo(f"opendbc:   bundled, openpilot {bundle['openpilot']}'s ({(bundle['opendbc'] or 'unknown')[:12]})")
  else:
    click.echo(f"openpilot: no checkout: {env.NO_OPENDBC}")
    raise SystemExit(1)
  stale = reader.stale()
  for why in stale:
    click.echo(f"out of date: {why}")
  if stale:
    click.echo("run rlogscan build")
    raise SystemExit(1)
  if reader.SHIPPED and reader.cereal_differs():
    click.echo(f"up to date; the checkout's cereal isn't {reader.BUILT_FROM}'s: rlogscan build reads the fields it "
               "adds")
  else:
    click.echo("up to date")


@main.command()
@click.option("--cxx", default="g++", show_default=True, help="the C++ compiler")
@click.option("--gen-cereal", is_flag=True, help="regenerate cereal's C++, as openpilot's scons does")
@click.option("--shipped", is_flag=True, hidden=True, help="the prebuilt reader for the PyPI wheels")
def build(cxx, gen_cereal, shipped):
  """build the reader against the openpilot checkout, generating cereal's C++ first if it hasn't been"""
  import subprocess

  from rlogscan.build import OUT
  from rlogscan.build import build as run
  try:
    cereal_hash = run(cxx, gen_cereal, echo=lambda s: click.echo(s, err=True), shipped=shipped)
  except (RuntimeError, subprocess.CalledProcessError) as e:
    raise click.ClickException(str(e)) from None
  click.echo(f"built {OUT} (cereal {cereal_hash[:12]})")


# ***** arguments *****

def parse_message(s: str) -> str | int:
  try:
    return int(s, 0)
  except ValueError:
    return s


def parse_dbc(specs) -> tuple[dict | None, list[str]]:
  """--dbc values: the overrides (by role or by bus) and the bare names picked"""
  roles: dict[str, list[str]] = {}
  buses: dict[int, list[str]] = {}
  picks = []
  for spec in specs:
    if "=" not in spec:
      picks.append(spec)
      continue
    key, value = spec.split("=", 1)
    if not key or not value:
      raise click.BadParameter(f"{spec!r}: use role=path, bus=name or a DBC name", param_hint="--dbc")
    (buses.setdefault(int(key), []) if key.isdigit() else roles.setdefault(key, [])).append(value)
  if roles and buses:
    raise click.BadParameter("override by role or by bus, not both", param_hint="--dbc")
  return (roles or buses or None), picks


def parse_path(s: str | None) -> list:
  """--path: '*' for every element of a list event, else '/'-separated steps, name or name[i]"""
  if not s:
    return []
  from rlogscan.reader import ALL
  if s == "*":
    return [ALL]
  steps = []
  for step in s.split("/"):
    name, _, index = step.partition("[")
    steps.append((name, int(index.rstrip("]"))) if index else name)
  return steps


def open_target(target, root, n, seed, segments, dbc, download=True):
  if target.startswith("ccs:"):
    from rlogscan.carsegments import CarSegments
    cs = CarSegments(target[4:].split(","), root=root, n=n, seed=seed, dbc=dbc, segments=list(segments) or None)
    missing = len(cs) - len(cs.present())
    if missing and not download:
      click.echo(f"{missing} of {len(cs)} segments not in {cs.root}: reading the {len(cs) - missing} there", err=True)
    elif missing:
      click.echo(f"downloading {missing} of {len(cs)} segments into {cs.root}", err=True)
      for name, error in cs.download().items():
        click.echo(f"{name}: {error}", err=True)
    return cs
  if n is not None or seed is not None or segments or not download:
    raise click.UsageError("--n, --seed, --segment and --no-download are for ccs: targets")
  from rlogscan.route import Route
  return Route(target, dbc)


def tables(t, fn) -> list:
  """fn(Route) for the target: the route's one Table, or one per CCS segment (failures reported on stderr)"""
  from rlogscan.carsegments import CarSegments
  from rlogscan.route import Route, segment_key
  if not isinstance(t, CarSegments):
    return [fn(t)]
  results, errors = t.map(lambda seg: fn(Route([seg.path], seg.dbc)))
  for name, error in errors.items():
    click.echo(f"{name}: {error}", err=True)
  if not results:
    raise click.ClickException("no segment gave a result")
  return [results[k] for k in sorted(results, key=segment_key)]


def _fmt(v) -> str:
  if isinstance(v, (bool, np.bool_)):
    return str(int(v))
  if isinstance(v, (float, np.floating)):
    return f"{v:.10g}"
  return str(v)


def write_csv(tabs, out, columns=None):
  """rows of the tables, the segment by name first, then the given columns (else all but the bookkeeping ones)"""
  names = columns or [k for k in tabs[0].names if k not in META_COLUMNS]
  w = csv.writer(out, lineterminator="\n")
  w.writerow(["segment", *names])
  for tab in tabs:
    segment_names = tab.meta.get("segments", [])
    cols = [tab[k].tolist() for k in names]
    for i, seg in enumerate(tab["segment"].tolist()):
      w.writerow([segment_names[seg] if segment_names else seg, *(_fmt(c[i]) for c in cols)])


def target_options(f):
  """TARGET and the options every query takes"""
  for option in reversed([
    click.argument("target"),
    click.option("--root", help="where CCS segments are (or go): else RLOGSCAN_CCS"),
    click.option("--n", type=int, help="ccs: only this many segments (the first, or a sample with --seed)"),
    click.option("--seed", type=int, help="ccs: sample --n segments with this seed"),
    click.option("--segment", "segments", multiple=True, help="ccs: only these segments (dongle/route/segment)"),
    click.option("--download/--no-download", default=True,
                 help="ccs: fetch the segments missing from --root first (default), or read only those there"),
    click.option("--src", type=int, help="only this src (bus; 128 + bus sent by openpilot, 192 + bus rejected)"),
    click.option("--dbc", "dbc_specs", multiple=True, help="role=path or bus=name to override; a name to pick"),
  ]):
    f = option(f)
  return f


def friendly(f):
  """a bad name, a missing file or an ambiguous DBC as a one-line error, not a traceback"""
  @functools.wraps(f)
  def wrapper(*args, **kwargs):
    try:
      return f(*args, **kwargs)
    except (ValueError, KeyError, FileNotFoundError, TypeError) as e:
      raise click.ClickException(str(e.args[0]) if e.args else repr(e)) from e
  return wrapper


def _one_pick(picks) -> str | None:
  if len(picks) > 1:
    raise click.BadParameter("pick one DBC by name (compare takes two)", param_hint="--dbc")
  return picks[0] if picks else None


def parse_bits(specs) -> dict[str, str]:
  """--bits NAME=START|SIZE@ORDER+[(FACTOR,OFFSET)], repeatable: {name: spec}, in the order given"""
  out = {}
  for spec in specs:
    name, eq, bits = spec.partition("=")
    if not eq or not name or name in out:
      raise click.BadParameter(f"{spec!r}: give NAME=START|SIZE@ORDER+, each NAME once, e.g. 'B1=15|8@0+', quoted",
                               param_hint="--bits")
    out[name] = bits
  return out


def _undecoded(msg, event, fields, src, pick, dbc_given, raw, bits):
  """the query of --raw or --bits: a message's frames by address, read without a DBC"""
  if raw and bits:
    raise click.UsageError("--raw or --bits, not both")
  if event is not None:
    raise click.UsageError("--raw and --bits are for --msg, not --event")
  if fields:
    raise click.UsageError("--field picks a DBC's signals; --bits names its own")
  if dbc_given or pick is not None:
    raise click.UsageError("--raw and --bits read no DBC: --dbc doesn't apply")
  message = parse_message(msg) if msg is not None else None
  if not isinstance(message, int):
    raise click.UsageError("--raw and --bits read a message by address, e.g. --msg 0x21d")
  if raw:
    return (lambda r: r.raw(message, src)), None
  specs = parse_bits(bits)
  from rlogscan.decode import bits_dbc
  bits_dbc(message, specs)  # a bad spec, before any segment is read
  return (lambda r: r.bits(message, specs, src)), None


def _query(msg, event, fields, path, src, pick, picks_columns: bool, raw=False, bits=(), dbc_given=False):
  """the per-route query, a message or an event's fields, and the columns --field picks of a message's (when the
  command picks columns). An option that doesn't apply to the query is an error, never silently ignored"""
  if (msg is None) == (event is None):
    raise click.UsageError("give --msg or --event")
  if raw or bits:
    return _undecoded(msg, event, fields, src, pick, dbc_given, raw, bits)
  if event is not None:
    if not fields:
      raise click.UsageError("--event needs --field")
    if src is not None or pick is not None:
      raise click.UsageError("--src and a --dbc name are for --msg, not --event")
    return (lambda r: r.event(event, list(fields), parse_path(path))), None
  if path:
    raise click.UsageError("--path is for --event, not --msg")
  if fields and not picks_columns:
    raise click.UsageError("--field picks the columns dump writes; runs writes the stretches themselves")
  message = parse_message(msg)
  return (lambda r: r.msg(message, src, pick)), (list(fields) or None)


def parse_with(spec: str, option="--with", signals_needed=True) -> tuple[str, str | int, int | None, list[str]]:
  """--with [PREFIX=]MSG[@SRC]:SIG[,SIG...]: the prefix of the columns it adds, the message, its src and signals"""
  prefix, _, rest = spec.rpartition("=")
  head, _, sigs = rest.partition(":")
  message, _, src = head.partition("@")
  signals = [s for s in sigs.split(",") if s]
  if not message or (signals_needed and not signals) or (src and not src.isdigit()):
    raise click.BadParameter(f"{spec!r}: use MSG[@SRC]:SIG[,SIG], e.g. CAM_LANEINFO@2:LAS_FAULT", param_hint=option)
  return (f"{prefix}_" if prefix else ""), parse_message(message), (int(src) if src else None), signals


def _joining(query, withs, max_age):
  """the query, then each --with message's latest signals joined onto its rows (Table.asof)"""
  joins = [parse_with(w) for w in withs]
  if max_age is not None and not joins:
    raise click.UsageError("--max-age is for --with")

  def joined(tab, r):
    for prefix, message, src, signals in joins:
      tab = tab.asof(r.msg(message, src), signals, max_age, prefix)
    return tab
  return ((lambda r: joined(query(r), r)) if joins else query), (joined if joins else None)


def _joined_columns(tab) -> list[str]:
  return [k for j in tab.meta.get("joined", []) for k in j["columns"]]


def with_options(f):
  """--with and --max-age: other messages' latest values on each row, usable in --where"""
  for option in reversed([
    click.option("--with", "withs", multiple=True,
                 help="repeatable: [PREFIX=]MSG[@SRC]:SIG[,SIG], each row with that message's latest values (at or "
                      "before it) and their age as MSG_age, e.g. CAM_LANEINFO@2:LAS_FAULT,CAMERA_BLINDED"),
    click.option("--max-age", type=float, help="seconds: a --with value older than this is NaN"),
  ]):
    f = option(f)
  return f


@contextlib.contextmanager
def _output(out):
  """the --out file, else stdout"""
  if not out:
    yield sys.stdout
    return
  with open(out, "w", newline="") as f:
    yield f


def _own(tab) -> list[str]:
  """a message table's decoded columns"""
  return [k for k in tab.names if k not in ("t", "segment", "src", "_row")]


# ***** queries *****

@main.command()
@target_options
@click.option("--msg", help="a CAN message, by name or address")
@click.option("--event", help="an openpilot event, e.g. carState")
@click.option("--field", "fields", multiple=True,
              help="repeatable: with --msg, only these signals; with --event, its fields (name, name[i], name[len])")
@click.option("--path", help="for --event: '*' for every element of a list event, or steps a/b[1]")
@click.option("--raw", is_flag=True, help="with --msg ADDRESS: each frame's bytes in hex (the first 8), no DBC")
@click.option("--bits", multiple=True,
              help="repeatable, with --msg ADDRESS: NAME=START|SIZE@ORDER+ [(FACTOR,OFFSET)], an ad hoc signal in DBC "
                   "notation (ORDER 1 Intel, 0 Motorola; - for signed), no DBC needed, e.g. 'B1=15|8@0+', quoted")
@with_options
@click.option("--where", help='keep the rows where this holds, e.g. "(SPEED > 5) & (ACC_ACTIVE == 0)"')
@click.option("--out", type=click.Path(dir_okay=False), help="the CSV file, else stdout")
@friendly
def dump(target, root, n, seed, segments, download, src, dbc_specs, msg, event, fields, path, raw, bits, withs,
         max_age, where, out):
  """the rows of a message or an event, as CSV"""
  overrides, picks = parse_dbc(dbc_specs)
  query, signals = _query(msg, event, fields, path, src, _one_pick(picks), picks_columns=True, raw=raw, bits=bits,
                          dbc_given=bool(dbc_specs))
  query, _ = _joining(query, withs, max_age)
  tabs = tables(open_target(target, root, n, seed, segments, overrides, download), query)
  if where:
    tabs = [tab.where(where) for tab in tabs]
  columns = None
  if signals:
    joined = _joined_columns(tabs[0])
    unknown = [s for s in signals if s not in tabs[0] or s in joined]
    if unknown:
      own = [k for k in _own(tabs[0]) if k not in joined]
      raise click.BadParameter(f"no signal {unknown}; there are {own}", param_hint="--field")
    columns = ["t", "src", *signals, *joined]
  with _output(out) as f:
    write_csv(tabs, f, columns)


@main.command()
@target_options
@click.option("--msg", help="a CAN message, by name or address")
@click.option("--event", help="an openpilot event, e.g. carState")
@click.option("--field", "fields", multiple=True, help="with --event, its fields (repeatable)")
@click.option("--path", help="for --event: '*' or steps a/b[1]")
@click.option("--raw", is_flag=True, help="with --msg ADDRESS: each frame's bytes in hex (the first 8), no DBC")
@click.option("--bits", multiple=True,
              help="repeatable, with --msg ADDRESS: NAME=START|SIZE@ORDER+ [(FACTOR,OFFSET)], an ad hoc signal in DBC "
                   "notation (ORDER 1 Intel, 0 Motorola; - for signed), no DBC needed, e.g. 'B1=15|8@0+', quoted")
@with_options
@click.option("--where", required=True, help='the condition, e.g. "STOPPING == 1"')
@click.option("--out", type=click.Path(dir_okay=False), help="the CSV file, else stdout")
@friendly
def runs(target, root, n, seed, segments, download, src, dbc_specs, msg, event, fields, path, raw, bits, withs,
         max_age, where, out):
  """the stretches of consecutive rows where a condition holds, as CSV"""
  overrides, picks = parse_dbc(dbc_specs)
  query, _ = _query(msg, event, fields, path, src, _one_pick(picks), picks_columns=False, raw=raw, bits=bits,
                    dbc_given=bool(dbc_specs))
  query, _ = _joining(query, withs, max_age)
  t = open_target(target, root, n, seed, segments, overrides, download)
  tabs = [tab.where(where).runs() for tab in tables(t, query)]
  with _output(out) as f:
    write_csv(tabs, f)


@main.command()
@target_options
@click.option("--msg", required=True, help="a CAN message, by name or address")
@with_options
@click.option("--where", help='only the rows where this holds, e.g. "LAS_FAULT == 1" with --with')
@friendly
def check(target, root, n, seed, segments, download, src, dbc_specs, msg, withs, max_age, where):
  """a message's frames, checksums, counters and signal values over every segment, as Markdown"""
  overrides, picks = parse_dbc(dbc_specs)
  _, joined = _joining(None, withs, max_age)

  def prepare(tab, r):
    tab = joined(tab, r) if joined else tab
    return tab.where(where) if where else tab
  t = open_target(target, root, n, seed, segments, overrides, download)
  click.echo(_check(t, parse_message(msg), src, _one_pick(picks), prepare if joined or where else None).markdown())


def _check(t, message, src, pick, prepare=None):
  from rlogscan.carsegments import CarSegments, check_segments
  if isinstance(t, CarSegments):
    chk = t.check(message, src, pick, prepare=prepare)
  else:
    chk = check_segments(t.segments, message, src, pick, prepare=prepare)
  for name, error in chk.errors.items():
    click.echo(f"{name}: {error}", err=True)
  if not chk.summary["segments"]:
    raise click.ClickException(f"no segment could be checked: {len(chk.errors)} failed, as above" if chk.errors
                               else "no segments to check")
  return chk


@main.command()
@target_options
@click.option("--msg", required=True, help="a CAN message, by name or address")
@click.option("--out", type=click.Path(dir_okay=False), help="a route's CSV file, else stdout")
@friendly
def compare(target, root, n, seed, segments, download, src, dbc_specs, msg, out):
  """one message through two DBCs: a route's frames side by side (CSV), or a CCS check through each (Markdown)"""
  from rlogscan.carsegments import CarSegments
  overrides, picks = parse_dbc(dbc_specs)
  if len(picks) != 2:
    raise click.BadParameter("name the two DBCs to compare: --dbc A --dbc B", param_hint="--dbc")
  t = open_target(target, root, n, seed, segments, overrides, download)
  message = parse_message(msg)
  if isinstance(t, CarSegments):
    for pick in picks:
      click.echo(f"### through {pick}\n\n{_check(t, message, src, pick).markdown()}\n")
    return
  a, b = (t.msg(message, src, pick) for pick in picks)
  with _output(out) as f:
    write_csv([side_by_side(a, b, *picks)], f)


@main.command()
@target_options
@click.option("--msg", "msgs", multiple=True,
              help="repeatable: MSG[@SRC][:SIG,SIG], a track per signal (all of them without :SIG), per src")
@click.option("--event", "events", multiple=True, help="repeatable: EVENT:FIELD[,FIELD], e.g. carState:vEgo,aEgo")
@click.option("--title", help="the page's title, else the target")
@click.option("--out", required=True, type=click.Path(dir_okay=False), help="the HTML file to write")
@friendly
def plot(target, root, n, seed, segments, download, src, dbc_specs, msgs, events, title, out):
  """a timeline of signals on one time axis, each signal's srcs overlaid: a self-contained HTML page"""
  from rlogscan.plot import LANES, LINES, Panel, Series, timeline
  if not msgs and not events:
    raise click.UsageError("give --msg or --event")
  overrides, picks = parse_dbc(dbc_specs)
  pick = _one_pick(picks)
  r = _one_route(open_target(target, root, n, seed, segments, overrides, download), overrides)
  panels = []
  for spec in msgs:
    _, message, msg_src, signals = parse_with(spec, "--msg", signals_needed=False)
    tab = r.msg(message, msg_src if msg_src is not None else src, pick)
    unknown = [s for s in signals if s not in tab or s in ("t", "segment", "src", "_row")]
    if unknown:
      raise click.BadParameter(f"no signal {unknown} in {tab.meta['message']}; there are {_own(tab)}",
                               param_hint="--msg")
    srcs = sorted(set(tab["src"].tolist()))
    for k in signals or _own(tab):
      series = [Series(f"{tab.meta['message']}.{k}", describe_src(s), tab["t"][tab["src"] == s],
                       tab[k][tab["src"] == s].astype(float)) for s in srcs]
      flag = all(np.isin(s.v[~np.isnan(s.v)], (0, 1)).all() for s in series)  # 0/1: a lane per src
      panels.append(Panel(f"{tab.meta['message']}.{k}", "", LANES if flag else LINES, series))
  for spec in events:
    event, _, fields = spec.partition(":")
    fields = [f for f in fields.split(",") if f]
    if not event or not fields:
      raise click.BadParameter(f"{spec!r}: use EVENT:FIELD[,FIELD], e.g. carState:vEgo", param_hint="--event")
    tab = r.event(event, fields)
    panels += [Panel(f"{event}.{k}", "", LINES, [Series(f"{event}.{k}", "event", tab["t"], tab[k].astype(float))])
               for k in fields]
  page = timeline(panels, [seg.start for seg in r.segments], [seg.name for seg in r.segments], title or target)
  with open(out, "w") as f:
    f.write(page)
  series = [s for p in panels for s in p.series]
  click.echo(f"{out}: {len(series)} series in {len(panels)} panels, {sum(len(s.t) for s in series)} points", err=True)


@main.command()
@target_options
@click.option("--title", help="the page's title, else the route")
@click.option("--after", type=click.FloatRange(min=0, min_open=True), default=25.0, show_default=True,
              help="seconds charted after the go, cut at the next stop")
@click.option("--out", required=True, type=click.Path(dir_okay=False), help="the HTML file to write")
@friendly
def stopgo(target, root, n, seed, segments, download, src, dbc_specs, title, after, out):
  """a card per stop (HTML): who held the car and from when, who asked to go and whether it wavered, each link
  from the go to moving timed, late or missing ones in red; a summary table compares the stops"""
  from rlogscan.stopgo import view
  if src is not None or dbc_specs and parse_dbc(dbc_specs)[1]:
    raise click.UsageError("--src and a --dbc name are for queries of one message, not stopgo")
  overrides, _ = parse_dbc(dbc_specs)
  r = _one_route(open_target(target, root, n, seed, segments, overrides, download), overrides)
  page, stops = view(r, title, after)
  with open(out, "w") as f:
    f.write(page)
  click.echo(f"{out}: {len(stops)} stops", err=True)


def _one_route(t, overrides):
  """the target as one Route: a ccs: target must name segments of a single route"""
  from rlogscan import ccs
  from rlogscan.carsegments import CarSegments
  from rlogscan.route import Route, segment_key
  if not isinstance(t, CarSegments):
    return t
  present = t.present()
  if len({s.rsplit("/", 1)[0] for s in present}) != 1:
    raise click.UsageError("plot one route: give --segment of a single dongle/route")
  return Route([ccs.local_path(s, t.root) for s in sorted(present, key=segment_key)], overrides)


# ***** ccs *****

@main.group("ccs")
def ccs_group():
  """the commaCarSegments index and downloads: platforms, what they hold, fetching them"""


def root_option(f):
  f = click.option("--refresh", is_flag=True,
                   help="ask Hugging Face for the index (and sizes) now, not the copy checked within a day")(f)
  return click.option("--root", help="where CCS segments are (or go): else RLOGSCAN_CCS")(f)


def _size(b: float) -> str:
  return f"{b / 1e9:.2f} GB" if b >= 1e9 else f"{b / 1e6:.1f} MB"


def _route(segment: str) -> str:
  return segment.rsplit("/", 1)[0]


def _count(n: int, word: str, markdown=False) -> str:
  return f"{n if markdown else format(n, ',')} {word}{'' if n == 1 else 's'}"


def _duration(seconds: float) -> str:
  m, s = divmod(round(seconds), 60)
  h, m = divmod(m, 60)
  return f"{h} h {m} min" if h else f"{m} min {s} s" if m else f"{seconds:.1f} s"


def _cell(v, markdown: bool) -> str:
  if v is None:
    return "-"
  if isinstance(v, float):
    return f"{v:.1f}" if markdown else f"{v:,.1f}"
  if isinstance(v, int):
    return str(v) if markdown else f"{v:,}"
  return str(v)


def _grid(columns, rows, markdown=False, left=1) -> str:
  """rows of values under their columns: aligned text, the first `left` columns to the left and the numbers to the
  right with thousands separators, or a Markdown table; None is a dash"""
  cells = [[_cell(v, markdown) for v in r] for r in rows]
  if markdown:
    return "\n".join(["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
                     + ["| " + " | ".join(r) + " |" for r in cells])
  widths = [max(len(c), *(len(r[i]) for r in cells)) for i, c in enumerate(columns)]

  def line(r):
    return "  ".join(c.ljust(w) if i < left else c.rjust(w) for i, (c, w) in enumerate(zip(r, widths, strict=True)))
  return "\n".join([line(columns), line(["-" * w for w in widths]), *(line(r).rstrip() for r in cells)])


def markdown_option(f):
  return click.option("--markdown", is_flag=True, help="Markdown tables, to paste, not aligned text")(f)


def _pick(names, root, n, seed, refresh=False) -> dict[str, str]:
  """{segment: platform} of the names (as ccs.select), in segment order, then the first --n or a --seed sample"""
  import random

  from rlogscan import ccs
  from rlogscan.route import segment_key
  if seed is not None and n is None:
    raise click.UsageError("--seed samples --n segments: give --n")
  picked = ccs.select(names, root, refresh)
  segments = sorted(picked, key=segment_key)
  if n is not None:
    segments = segments[:n] if seed is None else sorted(random.Random(seed).sample(segments, min(n, len(segments))),
                                                         key=segment_key)
  return {s: picked[s] for s in segments}


def _match(pattern: str, platform: str) -> bool:
  """a pattern matches a platform's name ignoring case and punctuation: cx5 and CX-5 both match MAZDA_CX5_2022"""
  def norm(s):
    return "".join(c for c in s.upper() if c.isalnum())
  return norm(pattern) in norm(platform)


@ccs_group.command("list")
@click.argument("pattern", required=False)
@root_option
@markdown_option
@friendly
def ccs_list(pattern, root, refresh, markdown):
  """the platforms (PATTERN: those whose name has it, e.g. cx5), each with its segments, routes and dongles in the
  index and the segments downloaded under --root"""
  from rlogscan import ccs
  db, here = ccs.database(root, refresh), ccs.downloaded(root)
  platforms = sorted(p for p in db if pattern is None or _match(pattern, p))
  if not platforms:
    raise click.ClickException(f"no platform of the CCS index matches {pattern!r}")
  rows = [[p, len(db[p]), len({_route(s) for s in db[p]}), len({s.split("/")[0] for s in db[p]}),
           len(here.intersection(db[p]))] for p in platforms]
  click.echo(_grid(["platform", "segments", "routes", "dongles", "downloaded"], rows, markdown))


@ccs_group.command("show")
@click.argument("names", nargs=-1, required=True)
@root_option
@click.option("--routes", is_flag=True, help="a row per route")
@click.option("--size", is_flag=True, help="the download size too, from the dataset's file listing")
@markdown_option
@friendly
def ccs_show(names, root, refresh, routes, size, markdown):
  """what NAMEs (platforms, dongles, dongle/routes or segments) hold: segments, routes and dongles in
  the index; of those downloaded, the bytes on disk, seconds, events and CAN frames, read from each log once and
  cached under --root. A segment that fails to read is reported on stderr"""
  from rlogscan import ccs
  from rlogscan.carsegments import cached_stats
  picked = _pick(names, root, None, None, refresh)
  here = sorted(ccs.downloaded(root).intersection(picked))
  read, errors = cached_stats(here, root)
  for s, error in sorted(errors.items()):
    click.echo(f"{s}: {error}", err=True)
  remote = ccs.sizes(picked, root, refresh=refresh) if size else {}

  def totals(segments) -> dict:
    got = [read[s] for s in segments if s in read]
    return {k: sum(g[k] for g in got) for k in ("seconds", "events", "frames", "bytes")} | {"read": len(got)}

  platforms = sorted(set(picked.values()))
  all_routes = sorted({_route(s) for s in picked})
  t = totals(picked)
  md = markdown
  title = ", ".join(names) + ("" if sorted(names) == platforms else f" ({', '.join(platforms)})")
  facts = [("index", (f"{_count(len(picked), 'segment', md)}, {_count(len(all_routes), 'route', md)}, "
                     f"{_count(len({s.split('/')[0] for s in picked}), 'dongle', md)}")),
           ("downloaded", f"{_count(len(here), 'segment', md)}, {_size(t['bytes'])}")]
  if t["read"]:
    facts.append(("logged", (f"{t['seconds']:.1f} s" if md else _duration(t["seconds"]))
                  + f", {_count(t['events'], 'event', md)}, {_count(t['frames'], 'CAN frame', md)}"))
  if size:
    missing = sum(b for s, b in remote.items() if s not in here)
    facts.append(("download size", f"{_size(sum(remote.values()))}, {_size(missing)} of it not yet here"
                  + (f"; {_count(len(picked) - len(remote), 'segment', md)} not in the dataset"
                     if len(remote) < len(picked) else "")))
  if md:
    lines = [f"**{title}**", ""] + [f"- {k}: {v}" for k, v in facts]
  else:
    width = max(len(k) for k, _ in facts)
    lines = [title] + [f"  {k.ljust(width)}  {v}" for k, v in facts]
  if routes:
    rows = []
    for r in all_routes:
      segments = [s for s in picked if _route(s) == r]
      rt = totals(segments)
      got = rt["read"] > 0
      rows.append([r, picked[segments[0]], len(segments), rt["read"], rt["seconds"] if got else None,
                   rt["events"] if got else None, rt["frames"] if got else None]
                  + ([_size(sum(remote.get(s, 0) for s in segments))] if size else []))
    columns = ["route", "platform", "segments", "downloaded", "seconds", "events", "CAN frames"]
    lines += ["", _grid(columns + (["download size"] if size else []), rows, md, left=2)]
  click.echo("\n".join(lines))


def _pick_options(f):
  for option in reversed([
    click.argument("names", nargs=-1, required=True),
    root_option,
    click.option("--n", type=int, help="only this many segments (the first, or a sample with --seed)"),
    click.option("--seed", type=int, help="sample --n segments with this seed"),
  ]):
    f = option(f)
  return f


@ccs_group.command("segments")
@_pick_options
@click.option("--present", is_flag=True, help="only those downloaded")
@click.option("--missing", is_flag=True, help="only those not downloaded")
@click.option("--path", "paths", is_flag=True, help="their local paths (where they are, or would go)")
@friendly
def ccs_segments(names, root, refresh, n, seed, present, missing, paths):
  """the segments of NAMEs (platforms, dongles, dongle/routes or segments), one per line in segment order, for
  --segment or other tools; --n and --seed pick before --present or --missing filter"""
  from rlogscan import ccs
  if present and missing:
    raise click.UsageError("--present or --missing, not both")
  picked = _pick(names, root, n, seed, refresh)
  if present or missing:
    here = ccs.downloaded(root)
    picked = {s: p for s, p in picked.items() if (s in here) == present}
  for s in picked:
    click.echo(ccs.local_path(s, root) if paths else s)


@ccs_group.command("download")
@_pick_options
@friendly
def ccs_download(names, root, refresh, n, seed):
  """download the segments of NAMEs (platforms, dongles, dongle/routes or segments) into --root, those not there
  yet; a failure is reported on stderr, the others go on, and running again retries it"""
  from rlogscan import ccs
  picked = _pick(names, root, n, seed, refresh)
  here = ccs.downloaded(root)
  todo = [s for s in picked if s not in here]
  click.echo(f"downloading {len(todo)} of {len(picked)} segments into {ccs.cache_root(root)}", err=True)
  failed = ccs.download(todo, root)[1]
  for s, error in sorted(failed.items()):
    click.echo(f"{s}: {error}", err=True)
  if failed:
    raise click.ClickException(f"{len(failed)} of {len(todo)} downloads failed: run again to retry them")
  click.echo(f"{len(todo)} downloaded, {len(picked) - len(todo)} were already there", err=True)


def describe_src(src: int) -> str:
  """what a src is: received on a bus, or openpilot's own frame sent to one (128 + bus) or rejected (192 + bus)"""
  if src >= 192:
    return f"src {src}: openpilot's, rejected for bus {src - 192}"
  if src >= 128:
    return f"src {src}: sent by openpilot on bus {src - 128}"
  return f"src {src}: received on bus {src}"


def side_by_side(a, b, name_a: str, name_b: str):
  """the frames both decode, the same (segment, src) in the same order: t, src, then each one's columns, prefixed"""
  from rlogscan.table import Table
  keys_a = set(zip(a["segment"].tolist(), a["src"].tolist(), strict=True))
  keys_b = set(zip(b["segment"].tolist(), b["src"].tolist(), strict=True))
  for only, name in ((keys_a - keys_b, name_a), (keys_b - keys_a, name_b)):
    for seg, src in sorted(only):
      click.echo(f"only {name} decodes src {src} of {a.meta['segments'][seg]}", err=True)
  both = sorted(keys_a & keys_b)
  if not both:
    raise click.ClickException(f"{name_a} and {name_b} decode no src in common")
  parts = []
  for seg, src in both:
    ra = (a["segment"] == seg) & (a["src"] == src)
    rb = (b["segment"] == seg) & (b["src"] == src)
    if not np.array_equal(a["t"][ra], b["t"][rb]):
      raise click.ClickException(f"{name_a} and {name_b} decode different frames of src {src}")  # never: same frames
    parts.append({"t": a["t"][ra], "segment": a["segment"][ra], "src": a["src"][ra]}
                 | {f"{name_a}:{k}": a[k][ra] for k in _own(a)} | {f"{name_b}:{k}": b[k][rb] for k in _own(b)})
  return Table({k: np.concatenate([p[k] for p in parts]) for k in parts[0]}, a.meta)


if __name__ == "__main__":
  main()
