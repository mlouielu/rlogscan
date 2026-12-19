"""A timeline of signals as one self-contained HTML page: a track per signal on a shared time axis.

  html = timeline([Track("CRZ_CTRL.ACC_ACTIVE", "src 0", t, v), ...], segment_starts, segment_names, title)

Time is seconds from the first segment's start, with each segment's start marked. The page draws every frame,
a pixel's frames as their min-max range when zoomed out, and holds each value until the next frame, as a CAN signal
holds, but for no longer than 5 of the track's mean intervals: past that the line breaks and the gap is shaded, so a
dropout is never drawn as a steady value. The wheel zooms, a drag pans, a double click resets, and hovering shows each
track's value at that time (the last at or before it, - in a gap). Nothing is loaded from outside the page.
"""
import html as _html
import json
from typing import NamedTuple

import numpy as np


class Track(NamedTuple):
  name: str
  where: str  # its src, or the event
  t: np.ndarray
  v: np.ndarray


def _numbers(a: np.ndarray, digits: int) -> list:
  """rounded floats, NaN as null"""
  a = np.round(np.asarray(a, np.float64), digits)
  out = a.tolist()
  for i in np.flatnonzero(np.isnan(a)).tolist():
    out[i] = None
  return out


def _hold(t: np.ndarray) -> float | None:
  """how long a value is drawn held with no new frame: 5 of the track's mean intervals; past it, a gap. None (for
  ever) with fewer than two frames"""
  if len(t) < 2 or t[-1] <= t[0]:
    return None
  return 5 * float(t[-1] - t[0]) / (len(t) - 1)


def timeline(tracks: list[Track], segment_starts: list[float], segment_names: list[str], title: str) -> str:
  t0 = float(segment_starts[0]) if segment_starts else min((float(tr.t[0]) for tr in tracks if len(tr.t)), default=0)
  data = {
    "tracks": [{"name": tr.name, "where": tr.where, "t": _numbers(np.asarray(tr.t) - t0, 4),
                "v": _numbers(tr.v, 6), "hold": _hold(tr.t)} for tr in tracks],
    "segments": [{"t": float(s) - t0, "name": n} for s, n in zip(segment_starts, segment_names, strict=True)],
  }
  payload = json.dumps(data, separators=(",", ":"), allow_nan=False).replace("</", "<\\/")
  return _PAGE.replace("__TITLE__", _html.escape(title)).replace("__DATA__", payload)


_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root { --bg: #ffffff; --fg: #1f2328; --muted: #656d76; --grid: #d8dee4; --line: #0969da; --seg: #bf8700;
        --cursor: #cf222e; --panel: #f6f8fa; }
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) { --bg: #0d1117; --fg: #e6edf3; --muted: #8d96a0; --grid: #30363d;
                                    --line: #4493f8; --seg: #d29922; --cursor: #f85149; --panel: #161b22; }
}
:root[data-theme="dark"] { --bg: #0d1117; --fg: #e6edf3; --muted: #8d96a0; --grid: #30363d; --line: #4493f8;
                           --seg: #d29922; --cursor: #f85149; --panel: #161b22; }
body { margin: 0; padding: 16px; background: var(--bg); color: var(--fg);
       font: 13px/1.4 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
h1 { font-size: 15px; margin: 0 0 4px; }
.hint { color: var(--muted); margin-bottom: 12px; }
.row { display: flex; align-items: stretch; border-top: 1px solid var(--grid); }
.label { width: 220px; flex: none; padding: 6px 8px 6px 0; overflow: hidden; }
.label .name { overflow-wrap: anywhere; }
.label .where, .label .range { color: var(--muted); }
.label .value { font-weight: 600; min-height: 1.4em; }
canvas { flex: 1; min-width: 0; height: 64px; display: block; cursor: crosshair; }
#axis { height: 28px; }
#readout { position: sticky; top: 0; background: var(--panel); padding: 6px 8px; margin-bottom: 8px;
           border: 1px solid var(--grid); border-radius: 6px; min-height: 1.4em; z-index: 1; }
@media (max-width: 600px) { .label { width: 120px; } }
</style>
</head>
<body>
<h1>__TITLE__</h1>
<div class="hint">wheel: zoom &middot; drag: pan &middot; double click: reset &middot; hover: values at that time</div>
<div id="readout">&nbsp;</div>
<div id="tracks"></div>
<div class="row"><div class="label"></div><canvas id="axis"></canvas></div>
<script>
const DATA = __DATA__;
const tracks = DATA.tracks, segments = DATA.segments;
let lo = Infinity, hi = -Infinity;
for (const tr of tracks) if (tr.t.length) { lo = Math.min(lo, tr.t[0]); hi = Math.max(hi, tr.t[tr.t.length - 1]); }
if (segments.length) lo = Math.min(lo, segments[0].t);
if (!isFinite(lo)) { lo = 0; hi = 1; }
if (hi <= lo) hi = lo + 1;
const full = [lo, hi];
let view = [lo, hi], cursor = null;

const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const fmt = v => v === null || v === undefined ? "-"
  : Number.isInteger(v) ? String(v) : v.toPrecision(6).replace(/\\.?0+$/, "");

function lastAtOrBefore(t, x) {  // index of the last t <= x, -1 before the first
  let a = 0, b = t.length;
  while (a < b) { const m = (a + b) >> 1; if (t[m] <= x) a = m + 1; else b = m; }
  return a - 1;
}

const container = document.getElementById("tracks");
for (const tr of tracks) {
  if (tr.hold === null) tr.hold = Infinity;  // one frame: held for ever
  let vmin = Infinity, vmax = -Infinity;
  for (const v of tr.v) if (v !== null) { vmin = Math.min(vmin, v); vmax = Math.max(vmax, v); }
  const seen = isFinite(vmin);
  const shown = !seen ? "no values" : vmin === vmax ? "always " + fmt(vmin) : fmt(vmin) + " .. " + fmt(vmax);
  tr.flag = seen && tr.v.every(v => v === null || v === 0 || v === 1);
  if (!seen) { vmin = 0; vmax = 1; }
  if (tr.flag) { vmin = 0; vmax = 1; }
  if (vmax === vmin) { vmin -= 0.5; vmax += 0.5; }
  tr.range = [vmin, vmax];
  const row = document.createElement("div");
  row.className = "row";
  row.innerHTML = '<div class="label"><div class="name"></div><div class="where"></div><div class="range"></div>' +
                  '<div class="value"></div></div><canvas></canvas>';
  row.querySelector(".name").textContent = tr.name;
  row.querySelector(".where").textContent = tr.where + ", " + tr.t.length + " frames";
  row.querySelector(".range").textContent = shown;
  tr.valueEl = row.querySelector(".value");
  tr.canvas = row.querySelector("canvas");
  container.appendChild(row);
}
const axis = document.getElementById("axis");

function setup(c) {
  const r = c.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  c.width = Math.max(1, Math.round(r.width * dpr)); c.height = Math.max(1, Math.round(r.height * dpr));
  const g = c.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0);
  return [g, r.width, r.height];
}
const xOf = (x, w) => (x - view[0]) / (view[1] - view[0]) * w;

function drawSegments(g, w, h) {
  g.strokeStyle = css("--seg"); g.lineWidth = 1; g.setLineDash([3, 3]);
  for (const s of segments) {
    const x = xOf(s.t, w);
    if (x >= 0 && x <= w) { g.beginPath(); g.moveTo(x + 0.5, 0); g.lineTo(x + 0.5, h); g.stroke(); }
  }
  g.setLineDash([]);
}

function drawTrack(tr) {
  const [g, w, h] = setup(tr.canvas);
  g.clearRect(0, 0, w, h);
  const t = tr.t, v = tr.v, hold = tr.hold;
  let i = Math.max(0, lastAtOrBefore(t, view[0]));
  const end = Math.min(t.length - 1, lastAtOrBefore(t, view[1]) + 1);
  g.fillStyle = css("--cursor"); g.globalAlpha = 0.1;  // the gaps: no frame for longer than a value holds
  for (let j = i; j < end; j++) {
    if (t[j + 1] - t[j] > hold) {
      const a = xOf(t[j], w), b = xOf(t[j + 1], w);
      g.fillRect(a, 0, Math.max(1, b - a), h);
    }
  }
  g.globalAlpha = 1;
  drawSegments(g, w, h);
  const pad = 6, [vmin, vmax] = tr.range;
  const yOf = v => h - pad - (v - vmin) / (vmax - vmin) * (h - 2 * pad);
  const runs = [];  // stretches of frames each held until the next, as [x, y] points
  let run = null;
  const point = (x, y) => { if (!run) runs.push(run = []); run.push([x, y]); };
  const frames = end - i + 1;
  if (frames > 2 * w) {  // zoomed out: each pixel column's frames as their first, range and last value
    let px = null, first = 0, mn = 0, mx = 0, last = 0;
    const flush = () => {
      if (px === null) return;
      const x = px + 0.5;
      point(x, yOf(first)); point(x, yOf(mn)); point(x, yOf(mx)); point(x, yOf(last)); point(x + 1, yOf(last));
      px = null;
    };
    for (; i <= end; i++) {
      if (v[i] === null) { flush(); run = null; continue; }
      if (i > 0 && t[i] - t[i - 1] > hold) { flush(); run = null; }
      const p = Math.floor(xOf(t[i], w));
      if (p !== px) { flush(); px = p; first = mn = mx = last = v[i]; }
      else { mn = Math.min(mn, v[i]); mx = Math.max(mx, v[i]); last = v[i]; }
    }
    flush();
  } else {  // a step per frame: the value holds until the next, or for at most hold
    for (; i <= end; i++) {
      if (v[i] === null) { run = null; continue; }
      const x = xOf(t[i], w), y = yOf(v[i]);
      const next = i + 1 < t.length ? t[i + 1] : t[i];
      point(x, y);
      if (next - t[i] > hold) { point(xOf(t[i] + hold / 5, w), y); run = null; }
      else point(xOf(next, w), y);
    }
  }
  const path = new Path2D();
  for (const r of runs) { path.moveTo(r[0][0], r[0][1]); for (const [x, y] of r) path.lineTo(x, y); }
  if (tr.flag) {  // a 0/1 signal: the time it's 1, filled
    g.save(); g.globalAlpha = 0.18; g.fillStyle = css("--line");
    for (const r of runs) {
      const fill = new Path2D(); fill.moveTo(r[0][0], yOf(0));
      for (const [x, y] of r) fill.lineTo(x, y);
      fill.lineTo(r[r.length - 1][0], yOf(0)); fill.closePath(); g.fill(fill);
    }
    g.restore();
  }
  g.strokeStyle = css("--line"); g.lineWidth = 1.5; g.lineJoin = "round";
  g.stroke(path);
  if (frames < w / 8) {  // few frames in view: mark each
    g.fillStyle = css("--line");
    for (let j = Math.max(0, lastAtOrBefore(t, view[0])); j <= end; j++) {
      if (v[j] !== null) { g.beginPath(); g.arc(xOf(t[j], w), yOf(v[j]), 2.5, 0, 2 * Math.PI); g.fill(); }
    }
  }
  if (cursor !== null) {
    const x = xOf(cursor, w);
    g.strokeStyle = css("--cursor"); g.lineWidth = 1;
    g.beginPath(); g.moveTo(x + 0.5, 0); g.lineTo(x + 0.5, h); g.stroke();
  }
}

function niceStep(span, n) {
  const raw = span / n, p = Math.pow(10, Math.floor(Math.log10(raw)));
  for (const m of [1, 2, 5, 10]) if (m * p >= raw) return m * p;
  return 10 * p;
}

function drawAxis() {
  const [g, w, h] = setup(axis);
  g.clearRect(0, 0, w, h);
  g.fillStyle = css("--muted"); g.strokeStyle = css("--grid"); g.font = "11px ui-monospace, monospace";
  const step = niceStep(view[1] - view[0], Math.max(2, Math.floor(w / 90)));
  for (let x = Math.ceil(view[0] / step) * step; x <= view[1]; x += step) {
    const px = xOf(x, w);
    g.beginPath(); g.moveTo(px + 0.5, 0); g.lineTo(px + 0.5, 6); g.stroke();
    g.fillText(fmt(+x.toFixed(6)) + " s", px + 2, 18);
  }
}

function segmentAt(x) {  // the segment at x, and x within it
  let at = null;
  for (const s of segments) if (s.t <= x) at = s;
  return at ? " · " + (x - at.t).toFixed(3) + " s into " + at.name : "";
}

function draw() {
  for (const tr of tracks) drawTrack(tr);
  drawAxis();
  const readout = document.getElementById("readout");
  if (cursor === null) { readout.innerHTML = "&nbsp;"; for (const tr of tracks) tr.valueEl.textContent = ""; return; }
  readout.textContent = "t = " + cursor.toFixed(3) + " s" + segmentAt(cursor);
  for (const tr of tracks) {
    const i = lastAtOrBefore(tr.t, cursor);
    tr.valueEl.textContent = i < 0 || cursor - tr.t[i] > tr.hold ? "-" : fmt(tr.v[i]);  // none in a gap
  }
}

let raf = 0;
const redraw = () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; draw(); }); };
const timeAt = (e, c) => {
  const r = c.getBoundingClientRect();
  return view[0] + (e.clientX - r.left) / r.width * (view[1] - view[0]);
};
let drag = null;
for (const c of [...tracks.map(tr => tr.canvas), axis]) {
  c.addEventListener("wheel", e => {
    e.preventDefault();
    const x = timeAt(e, c), k = Math.exp(e.deltaY * 0.002);
    let a = x - (x - view[0]) * k, b = x + (view[1] - x) * k;
    if (b - a > full[1] - full[0]) { a = full[0]; b = full[1]; }
    if (b - a < 0.01) return;
    view = [a, b]; redraw();
  }, { passive: false });
  c.addEventListener("mousedown", e => {
    drag = { x: e.clientX, view: view.slice(), w: c.getBoundingClientRect().width };
  });
  c.addEventListener("mousemove", e => { cursor = timeAt(e, c); redraw(); });
  c.addEventListener("mouseleave", () => { cursor = null; redraw(); });
  c.addEventListener("dblclick", () => { view = full.slice(); redraw(); });
}
window.addEventListener("mousemove", e => {
  if (!drag) return;
  const dt = (e.clientX - drag.x) / drag.w * (drag.view[1] - drag.view[0]);
  view = [drag.view[0] - dt, drag.view[1] - dt]; redraw();
});
window.addEventListener("mouseup", () => { drag = null; });
window.addEventListener("resize", redraw);
draw();
</script>
</body>
</html>
"""
