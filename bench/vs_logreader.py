#!/usr/bin/env python3
"""LogReader, with opendbc's CANParser, against rlogscan: the same reads of each segment, timed, and their values
checked to agree. A Markdown table of the totals goes to stdout.

  uv run bench/vs_logreader.py ccs:MAZDA_CX5_2022 --root ~/ccs [--n 100] [--seed 0]
  uv run bench/vs_logreader.py rlog.zst ... --msg BrakeSysFeatures --signal Veh_V_ActlBrk

Each task reads each segment from its file, as a script doing only that task would. The files are read once first,
so both sides find them in the page cache. The CAN signal goes through the DBC the car's port selects, which
CANParser is given by name, with checksum and counter checks off: every frame, as rlogscan decodes them.
"""
import argparse
import math
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from rlogscan import ccs, env
from rlogscan.carsegments import CarSegments
from rlogscan.dbcs import select
from rlogscan.reader import ALL, Log
from rlogscan.route import Route

env.use_openpilot()
from opendbc.can.parser import CANParser
from openpilot.tools.lib.logreader import LogReader


def lr_event(path, event, fields):
  out = []
  for m in LogReader(str(path)):
    if m.which() == event:
      v = getattr(m, event)
      items = v if hasattr(v, "__len__") else [v]  # a list event: a row per element
      out += [[getattr(x, f) for f in fields] for x in items]
  return out


def rls_event(path, event, fields):
  log = Log(path)
  try:
    return log.get(event, fields)[1]
  except (KeyError, ValueError):  # an event that is a list: a row per element
    return log.get(event, fields, path=[ALL])[1]


def lr_frames(path):
  return [(c.address, c.dat, c.src) for m in LogReader(str(path)) if m.which() == "can" for c in m.can]


def rls_frames(path):
  return Log(path).can()


def lr_signal(path, dbc, msg, signal, bus):
  frames = [(m.logMonoTime, [(c.address, c.dat, c.src) for c in m.can]) for m in LogReader(str(path))
            if m.which() == "can"]
  cp = CANParser(dbc, [(msg, math.nan)], bus)
  for st in cp.message_states.values():
    st.ignore_checksum = st.ignore_counter = True
  cp.update(frames)
  return cp.vl_all[msg][signal]


def rls_signal(path, msg, signal, bus):
  return Route([path]).msg(msg, src=bus)[signal]


def lr_messages(path, dbc, msgs, bus):
  """every signal of several messages, through one parser over the frames read once"""
  frames = [(m.logMonoTime, [(c.address, c.dat, c.src) for c in m.can]) for m in LogReader(str(path))
            if m.which() == "can"]
  cp = CANParser(dbc, [(msg, math.nan) for msg in msgs], bus)
  for st in cp.message_states.values():
    st.ignore_checksum = st.ignore_counter = True
  cp.update(frames)
  return {msg: cp.vl_all[msg] for msg in msgs}


def rls_messages(path, msgs, bus):
  """every signal of several messages: the route reads the frames once, and decodes each message from them"""
  r = Route([path])
  return {msg: r.msg(msg, src=bus) for msg in msgs}


def same_messages(x, y) -> bool:
  return all(np.array_equal(np.asarray(v, float), y[msg][sig]) for msg in x for sig, v in x[msg].items())


def times(a: float, b: float) -> str:
  """how many times faster b is than a: one decimal below 10"""
  r = a / b
  return f"{r:.1f}×" if r < 10 else f"{r:.0f}×"


def totals(paths, msg, msgs, bus) -> tuple[int, int, int, int]:
  """what the segments hold: events, CAN frames, and the frames of msg and of msgs on the bus"""
  events = frames = one = several = 0
  for p in paths:
    log = Log(p)
    events += log.span()[2]
    f = log.can()
    frames += len(f.t)
    r = Route([p])
    one += len(r.msg(msg, src=bus))
    several += sum(len(r.msg(m, src=bus)) for m in msgs)
  return events, frames, one, several


def timed(fn, paths):
  """fn over each path, in turn: (seconds, results)"""
  t = time.perf_counter()
  out = [fn(p) for p in paths]
  return time.perf_counter() - t, out


def threaded(fn, paths, workers):
  t = time.perf_counter()
  with ThreadPoolExecutor(workers) as pool:
    out = list(pool.map(fn, paths))
  return time.perf_counter() - t, out


def segments(targets, n, seed, root) -> list[Path]:
  paths = []
  for target in targets:
    if target.startswith("ccs:"):
      cars = CarSegments(target[4:].split(","), root=root, n=n, seed=seed)
      failed = cars.download()
      if failed:
        print(f"{len(failed)} segments failed to download, left out", file=sys.stderr)
      paths += [ccs.local_path(s, root) for s in cars.present()]
    else:
      paths.append(Path(target))
  return paths


def main():
  ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
  ap.add_argument("targets", nargs="+", help="ccs:PLATFORM[,PLATFORM] or rlog paths")
  ap.add_argument("--n", type=int, default=100, help="segments sampled from each ccs: target (default 100)")
  ap.add_argument("--seed", type=int, default=0)
  ap.add_argument("--root", help="where CCS segments are (or go): else RLOGSCAN_CCS")
  ap.add_argument("--event", default="pandaStates")
  ap.add_argument("--fields", default="voltage,current", help="the event's fields, comma-separated")
  ap.add_argument("--msg", default="ENGINE_DATA")
  ap.add_argument("--signal", default="SPEED")
  ap.add_argument("--msgs", default="ENGINE_DATA,CRZ_INFO,CRZ_CTRL",
                  help="several messages to read every signal of, comma-separated")
  ap.add_argument("--bus", type=int, default=0)
  ap.add_argument("--workers", type=int, default=8)
  args = ap.parse_args()

  paths = segments(args.targets, args.n, args.seed, args.root)
  if not paths:
    sys.exit("no segments")
  dbc = select(Log(paths[0])).buses[args.bus][0].name  # the port's DBC for the bus, as Route selects it
  mb = sum(p.stat().st_size for p in paths) / 1e6
  for p in paths:  # into the page cache, for both
    p.read_bytes()

  fields, msgs = args.fields.split(","), args.msgs.split(",")
  rows = []
  def task(name, lr_fn, rls_fn, same):
    (ta, a), (tb, b) = timed(lr_fn, paths), timed(rls_fn, paths)
    agree = sum(same(x, y) for x, y in zip(a, b, strict=True))
    rows.append((name, ta, tb, agree))
    return b

  task(f"`{args.event}`: {', '.join(fields)}", lambda p: lr_event(p, args.event, fields),
       lambda p: rls_event(p, args.event, fields),
       lambda x, y: np.array_equal(np.asarray(x, float).reshape(len(x), len(fields)), y))
  task("every CAN frame", lr_frames, rls_frames,
       lambda x, y: len(x) == len(y.t) and all(a == int(b) for (a, _, _), b in zip(x, y.address, strict=True)))
  task(f"`{args.msg}.{args.signal}`", lambda p: lr_signal(p, dbc, args.msg, args.signal, args.bus),
       lambda p: rls_signal(p, args.msg, args.signal, args.bus), lambda x, y: np.array_equal(np.asarray(x, float), y))
  task(f"every signal of {', '.join(msgs)}", lambda p: lr_messages(p, dbc, msgs, args.bus),
       lambda p: rls_messages(p, msgs, args.bus), same_messages)
  # both sides on the same threads
  tl, a = threaded(lambda p: lr_signal(p, dbc, args.msg, args.signal, args.bus), paths, args.workers)
  tc, b = threaded(lambda p: rls_signal(p, args.msg, args.signal, args.bus), paths, args.workers)
  agree_threaded = sum(np.array_equal(np.asarray(x, float), y) for x, y in zip(a, b, strict=True))

  routes = len({p.parent.parent for p in paths})
  events, frames, one, several = totals(paths, args.msg, msgs, args.bus)
  print(f"{len(paths)} segments of {routes} routes, {mb:,.0f} MB of rlog.zst: {events:,} events, "
        f"{frames:,} CAN frames; {one:,} {args.msg} frames, {several:,} of {', '.join(msgs)}; "
        f"CAN through {dbc}, bus {args.bus}\n")
  print("| task | LogReader | rlogscan | faster | values agree |")
  print("|---|---|---|---|---|")
  for name, ta, tb, agree in rows:
    print(f"| {name} | {ta:.2f} s | {tb:.2f} s | {times(ta, tb)} | {agree} of {len(paths)} segments |")
  print(f"| `{args.msg}.{args.signal}`, {args.workers} threads each | {tl:.2f} s | {tc:.2f} s | {times(tl, tc)} | "
        f"{agree_threaded} of {len(paths)} segments |")


if __name__ == "__main__":
  main()
