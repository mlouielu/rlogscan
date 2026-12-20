"""Timelines of signals as one self-contained HTML page: panels on a shared time axis.

  page = timeline([Panel("Speed", "m/s", LINES, [Series("carState.vEgo", "event", t, v), ...]),
                   Panel("State", "", LANES, [Series("CRZ_INFO.ACC_ACTIVE", "src 0", t, v, labels), ...])],
                  segment_starts, segment_names, title, stops)

A LINES panel overlays its series on one y axis, so they share a unit; a LANES panel gives each series a thin lane,
filled where it is not 0 and named by its value table (HOLDING, not 3). Time is seconds from the first segment's
start, each segment's start marked. A value holds until the next frame, as a CAN signal holds, but for no longer
than 5 of its series' mean intervals: past that the line breaks (and a lane's gap is shaded), so a dropout never
draws as a steady value. Stops, when given, are listed in a table above; a row zooms to the stop, and they are
shaded on every panel. The wheel zooms, a drag pans, a double click resets, and hovering shows every series' value
at that time (the last frame at or before it, - in a gap): that frame is marked with a dot, and its time is given
beside the value. A click locks that time, so it stays while scrolling; a click on it or Esc unlocks it. Zoomed
in, every frame gets a dot. Nothing is loaded from outside the page.
"""
import html as _html
import json
from typing import NamedTuple

import numpy as np

from rlogscan.route import segment_key

LINES = "lines"
LANES = "lanes"


class Series(NamedTuple):
  name: str
  where: str  # its src, or the event
  t: np.ndarray
  v: np.ndarray
  labels: dict[int, str] | None = None  # value names, from the DBC


class Panel(NamedTuple):
  title: str
  unit: str
  kind: str  # LINES or LANES
  series: list[Series]


def _numbers(a: np.ndarray, digits: int) -> list:
  """rounded floats, NaN as null"""
  a = np.round(np.asarray(a, np.float64), digits)
  out = a.tolist()
  for i in np.flatnonzero(np.isnan(a)).tolist():
    out[i] = None
  return out


def _hold(t: np.ndarray) -> float | None:
  """how long a value is drawn held with no new frame: 5 of the series' mean intervals; past it, a gap. None (for
  ever) with fewer than two frames"""
  if len(t) < 2 or t[-1] <= t[0]:
    return None
  return 5 * float(t[-1] - t[0]) / (len(t) - 1)


def timeline(panels: list[Panel], segment_starts: list[float], segment_names: list[str], title: str,
             stops: list[dict] | None = None, notes: list[str] | None = None) -> str:
  """the page; stops are {"t0", "t1", "cells": {column: text}}, in route time, and notes lines under the panels"""
  firsts = [float(s.t[0]) for p in panels for s in p.series if len(s.t)]
  t0 = float(segment_starts[0]) if segment_starts else min(firsts, default=0)
  data = {
    "panels": [{"title": p.title, "unit": p.unit, "kind": p.kind, "series": [
      {"name": s.name, "where": s.where, "t": _numbers(np.asarray(s.t) - t0, 4), "v": _numbers(s.v, 6),
       "hold": _hold(np.asarray(s.t)), "labels": {str(k): v for k, v in (s.labels or {}).items()}}
      for s in p.series]} for p in panels if p.series],
    "segments": [{"t": float(s) - t0, "name": n, "n": k if segment_key(n)[1] < 0 else segment_key(n)[1]}
                 for k, (s, n) in enumerate(zip(segment_starts, segment_names, strict=True))],
    "stops": [st | {"t0": st["t0"] - t0, "t1": st["t1"] - t0} for st in stops or []],
    "notes": notes or [],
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
:root {
  color-scheme: light;
  --page: #f9f9f7; --surface: #fcfcfb; --ink: #0b0b0b; --ink-2: #52514e; --muted: #898781; --grid: #e1e0d9;
  --axis: #c3c2b7; --border: rgba(11,11,11,0.10); --gap: #d03b3b; --stop: #898781; --cursor: #0b0b0b;
  --s1: #2a78d6; --s2: #eb6834; --s3: #1baf7a; --s4: #eda100; --s5: #e87ba4; --s6: #008300; --s7: #6250d6;
  --s8: #e34948;
}
@media (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) {
    color-scheme: dark;
    --page: #0d0d0d; --surface: #1a1a19; --ink: #f0efec; --ink-2: #c3c2b7; --muted: #898781; --grid: #2c2c2a;
    --axis: #383835; --border: rgba(255,255,255,0.10); --cursor: #f0efec;
    --s1: #3987e5; --s2: #d95926; --s3: #199e70; --s4: #c98500; --s5: #d55181; --s6: #008300; --s7: #9085e9;
    --s8: #e66767;
  }
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --page: #0d0d0d; --surface: #1a1a19; --ink: #f0efec; --ink-2: #c3c2b7; --muted: #898781; --grid: #2c2c2a;
  --axis: #383835; --border: rgba(255,255,255,0.10); --cursor: #f0efec;
  --s1: #3987e5; --s2: #d95926; --s3: #199e70; --s4: #c98500; --s5: #d55181; --s6: #008300; --s7: #9085e9;
  --s8: #e66767;
}
* { box-sizing: border-box; }
body { margin: 0; padding: 16px; background: var(--page); color: var(--ink);
       font: 13px/1.4 system-ui, -apple-system, "Segoe UI", sans-serif; }
h1 { font-size: 16px; margin: 0 0 2px; }
.hint, .note { color: var(--ink-2); }
.hint { margin-bottom: 12px; }
.card { background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 8px 12px;
        margin-bottom: 12px; }
table { border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums; }
th, td { text-align: left; padding: 3px 10px 3px 0; white-space: nowrap; }
th { color: var(--ink-2); font-weight: 500; border-bottom: 1px solid var(--grid); }
tbody tr { cursor: pointer; }
tbody tr:hover, tbody tr.current { background: color-mix(in srgb, var(--s1) 12%, transparent); }
td.flags { white-space: normal; color: var(--ink-2); }
.stops { max-height: 260px; overflow: auto; }
#head { position: sticky; top: 0; z-index: 2; background: var(--surface); border: 1px solid var(--border);
        border-radius: 8px; padding: 6px 12px 0; margin-bottom: 10px; }  /* a panel's border and padding: aligned */
#readout { min-height: 1.4em; font-variant-numeric: tabular-nums; }
.panel { background: var(--surface); border: 1px solid var(--border); border-radius: 8px; margin-bottom: 10px;
         padding: 8px 12px 6px; }
.panel h2 { font-size: 13px; font-weight: 600; margin: 0 0 4px; }
.panel h2 .unit { color: var(--ink-2); font-weight: 400; }
.legend { display: flex; flex-wrap: wrap; gap: 2px 16px; margin-bottom: 4px; }
.key { display: inline-flex; align-items: baseline; gap: 6px; }
.swatch { width: 12px; height: 3px; border-radius: 2px; display: inline-block; transform: translateY(-3px); }
.key .value { font-weight: 600; font-variant-numeric: tabular-nums; min-width: 4ch; }
.at { color: var(--muted); font-variant-numeric: tabular-nums; }
.key .where, .lane .where { color: var(--muted); }
.body { display: flex; }
.lanes-labels { width: 360px; flex: none; }  /* LABELS_W */
.lane { height: 22px; line-height: 22px; display: flex; gap: 6px; overflow: hidden; white-space: nowrap; }
.lane .value { font-weight: 600; margin-left: auto; font-variant-numeric: tabular-nums; }
.lane .at { padding-right: 8px; font-size: 11px; }
.axis-gutter { flex: none; }
canvas { flex: 1; min-width: 0; display: block; cursor: crosshair; }
.axis-row { display: flex; }
#axis { height: 24px; }
</style>
</head>
<body>
<h1>__TITLE__</h1>
<div class="hint">wheel: zoom &middot; drag: pan &middot; double click: whole route &middot; hover: every value at that
time &middot; shaded red: no frames (a gap) &middot; shaded gray: a stop</div>
<div id="stops"></div>
<div id="head">
<div id="readout">&nbsp;</div>
<div class="axis-row"><div class="axis-gutter" id="axis-gutter"></div><canvas id="axis"></canvas></div>
</div>
<div id="panels"></div>
<div id="notes"></div>
<script>
const DATA = __DATA__;
const panels = DATA.panels, segments = DATA.segments, stops = DATA.stops;
const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const fmt = v => v === null || v === undefined ? "-"
  : Number.isInteger(v) ? String(v) : v.toPrecision(5).replace(/\\.?0+$/, "");
const named = (s, v) => v === null || v === undefined ? "-" : (s.labels[String(v)] ?? fmt(v));
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function lastAtOrBefore(t, x) {  // index of the last t <= x, -1 before the first
  let a = 0, b = t.length;
  while (a < b) { const m = (a + b) >> 1; if (t[m] <= x) a = m + 1; else b = m; }
  return a - 1;
}
function frameAt(s, x) {  // the frame read at x: the last at or before it, -1 before the first or in a gap
  const i = lastAtOrBefore(s.t, x);
  return i < 0 || x - s.t[i] > s.hold ? -1 : i;
}
const DENSE = 6;  // px per frame: zoomed in past this, every frame gets a dot

let lo = Infinity, hi = -Infinity;
for (const p of panels) for (const s of p.series) {
  if (s.hold === null) s.hold = Infinity;  // one frame: held for ever
  if (s.t.length) { lo = Math.min(lo, s.t[0]); hi = Math.max(hi, s.t[s.t.length - 1]); }
  // runs: [start, end, value] of an unchanged value, broken at gaps; gaps: [start, end]
  s.runs = []; s.gaps = [];
  const tail = isFinite(s.hold) ? s.hold / 5 : 0;
  for (let i = 0; i < s.t.length; i++) {
    const next = i + 1 < s.t.length ? s.t[i + 1] : s.t[i];
    const gap = next - s.t[i] > s.hold;
    const end = gap || i + 1 === s.t.length ? s.t[i] + tail : next;
    const last = s.runs[s.runs.length - 1];
    if (last && last[2] === s.v[i] && last[1] === s.t[i]) last[1] = end;
    else s.runs.push([s.t[i], end, s.v[i]]);
    if (gap) s.gaps.push([s.t[i], next]);
  }
}
if (segments.length) lo = Math.min(lo, segments[0].t);
if (!isFinite(lo)) { lo = 0; hi = 1; }
if (hi <= lo) hi = lo + 1;
const full = [lo, hi];
let view = full.slice(), cursor = null, pointer = null, locked = null, current = -1;  // cursor: the time read

// ***** layout *****
const LANE = 22, LINES_H = 150, LABELS_W = 360;  // every canvas starts LABELS_W in: one time, one x
const container = document.getElementById("panels");
for (const p of panels) {
  const box = el("div", "panel");
  const h2 = el("h2", null, p.title);
  if (p.unit) h2.appendChild(el("span", "unit", " (" + p.unit + ")"));
  box.appendChild(h2);
  const body = el("div", "body");
  if (p.kind === "lines") {
    let vmin = Infinity, vmax = -Infinity;
    const legend = el("div", "legend");
    p.series.forEach((s, k) => {
      s.color = "--s" + (k % 8 + 1);
      for (const v of s.v) if (v !== null) { vmin = Math.min(vmin, v); vmax = Math.max(vmax, v); }
      const key = el("span", "key");
      const sw = el("span", "swatch"); sw.style.background = "var(" + s.color + ")";
      s.valueEl = el("span", "value", ""); s.atEl = el("span", "at", "");
      key.append(sw, s.valueEl, s.atEl, el("span", null, s.name), el("span", "where", s.where));
      legend.appendChild(key);
    });
    if (!isFinite(vmin)) { vmin = 0; vmax = 1; }
    vmin = Math.min(vmin, 0); vmax = Math.max(vmax, 0);  // zero always in view: the baseline
    if (vmax === vmin) vmax = vmin + 1;
    const padv = (vmax - vmin) * 0.06;
    p.range = [vmin - padv, vmax + padv];
    box.appendChild(legend);
    const gutter = el("div", "axis-gutter"); gutter.style.width = LABELS_W + "px";
    body.appendChild(gutter);
    p.canvas = el("canvas"); p.canvas.style.height = LINES_H + "px";
  } else {
    const labels = el("div", "lanes-labels");
    for (const s of p.series) {
      const lane = el("div", "lane");
      lane.title = s.name + " " + s.where;
      s.valueEl = el("span", "value", ""); s.atEl = el("span", "at", "");
      lane.append(el("span", null, s.name), el("span", "where", s.where), s.valueEl, s.atEl);
      labels.appendChild(lane);
    }
    body.appendChild(labels);
    p.canvas = el("canvas"); p.canvas.style.height = LANE * p.series.length + "px";
  }
  body.appendChild(p.canvas);
  box.appendChild(body);
  container.appendChild(box);
}
const axis = document.getElementById("axis");

if (stops.length) {
  const card = el("div", "card stops");
  const table = el("table");
  const head = el("tr");
  const columns = Object.keys(stops[0].cells);
  for (const c of ["#", ...columns]) head.appendChild(el("th", null, c));
  const thead = el("thead"); thead.appendChild(head);
  const tbody = el("tbody");
  stops.forEach((st, k) => {
    const tr = el("tr");
    tr.appendChild(el("td", null, String(k + 1)));
    for (const c of columns) tr.appendChild(el("td", c === "flags" ? "flags" : null, st.cells[c]));
    tr.addEventListener("click", () => showStop(k));
    st.row = tr;
    tbody.appendChild(tr);
  });
  table.append(thead, tbody);
  card.append(el("div", "note", stops.length + " stops: click one to zoom to it (n / p: next / previous)"), table);
  document.getElementById("stops").appendChild(card);
}
for (const n of DATA.notes) document.getElementById("notes").appendChild(el("div", "note", n));

function showStop(k) {
  if (k < 0 || k >= stops.length) return;
  current = k;
  for (const st of stops) st.row.classList.remove("current");
  stops[k].row.classList.add("current");
  view = [stops[k].t0 - 15, stops[k].t1 + 15];
  redraw();
}
window.addEventListener("keydown", e => {
  if (e.key === "n") showStop(Math.min(stops.length - 1, current + 1));
  if (e.key === "p") showStop(Math.max(0, current - 1));
});

// ***** drawing *****
function setup(c) {
  const r = c.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  c.width = Math.max(1, Math.round(r.width * dpr)); c.height = Math.max(1, Math.round(r.height * dpr));
  const g = c.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0);
  return [g, r.width, r.height];
}
const xOf = (x, w) => (x - view[0]) / (view[1] - view[0]) * w;

function timeTicks(w) {  // the times to mark, about every 90 px, on round numbers
  const step = niceStep(view[1] - view[0], Math.max(2, Math.floor(w / 90)));
  const out = [];
  for (let x = Math.ceil(view[0] / step) * step; x <= view[1]; x += step) out.push(+x.toFixed(6));
  return [out, step];
}
function timeLabel(x, step) {  // m:ss once the ticks are a minute or more apart, else seconds
  if (step >= 60) {
    const m = Math.floor(x / 60), sec = Math.round(x - 60 * m);
    return m + ":" + String(sec).padStart(2, "0");
  }
  return fmt(x) + " s";
}

function backdrop(g, w, h) {  // time gridlines, stops in gray, segment starts dashed
  g.strokeStyle = css("--grid"); g.lineWidth = 1;
  for (const x of timeTicks(w)[0]) {
    const px = Math.round(xOf(x, w)) + 0.5;
    g.beginPath(); g.moveTo(px, 0); g.lineTo(px, h); g.stroke();
  }
  g.fillStyle = css("--stop"); g.globalAlpha = 0.12;
  for (const st of stops) {
    const a = xOf(st.t0, w), b = xOf(st.t1, w);
    if (b >= 0 && a <= w) g.fillRect(a, 0, Math.max(1, b - a), h);
  }
  g.globalAlpha = 1;
  g.strokeStyle = css("--axis"); g.lineWidth = 1; g.setLineDash([3, 3]);
  for (const s of segments) {
    const x = Math.round(xOf(s.t, w)) + 0.5;
    if (x >= 0 && x <= w) { g.beginPath(); g.moveTo(x, 0); g.lineTo(x, h); g.stroke(); }
  }
  g.setLineDash([]);
}
function shadeGaps(g, s, w, y, h) {
  g.fillStyle = css("--gap"); g.globalAlpha = 0.14;
  for (const [a, b] of s.gaps) {
    const xa = xOf(a, w), xb = xOf(b, w);
    if (xb >= 0 && xa <= w) g.fillRect(xa, y, Math.max(1, xb - xa), h);
  }
  g.globalAlpha = 1;
}
function cursorLine(g, w, h) {  // the time read: bold when locked, the pointer then dashed beside it
  if (locked !== null && pointer !== null) {
    const x = Math.round(xOf(pointer, w)) + 0.5;
    g.strokeStyle = css("--cursor"); g.globalAlpha = 0.5; g.lineWidth = 1; g.setLineDash([3, 3]);
    g.beginPath(); g.moveTo(x, 0); g.lineTo(x, h); g.stroke(); g.globalAlpha = 1; g.setLineDash([]);
  }
  if (cursor === null) return;
  const x = Math.round(xOf(cursor, w)) + 0.5;
  g.strokeStyle = css("--cursor"); g.globalAlpha = locked === null ? 0.6 : 1; g.lineWidth = locked === null ? 1 : 2;
  g.beginPath(); g.moveTo(x, 0); g.lineTo(x, h); g.stroke(); g.globalAlpha = 1; g.lineWidth = 1;
}
function niceStep(span, n) {
  const raw = span / n, p = Math.pow(10, Math.floor(Math.log10(raw)));
  for (const m of [1, 2, 5, 10]) if (m * p >= raw) return m * p;
  return 10 * p;
}

function visibleRange(p) {  // the y range of the frames in view, zero kept in it: zoomed in, a stop fills the panel
  let lo = Infinity, hi = -Infinity;
  for (const s of p.series) {
    const a = Math.max(0, lastAtOrBefore(s.t, view[0])), b = lastAtOrBefore(s.t, view[1]);  // the frames on screen
    for (let i = a; i <= b; i++) if (s.v[i] !== null) { lo = Math.min(lo, s.v[i]); hi = Math.max(hi, s.v[i]); }
  }
  if (!isFinite(lo)) return p.range;
  lo = Math.min(lo, 0); hi = Math.max(hi, 0);
  if (hi - lo < 1e-9) hi = lo + 1;
  const pad = (hi - lo) * 0.08;
  return [lo - pad, hi + pad];
}

function drawLines(p) {
  const [g, w, h] = setup(p.canvas);
  g.clearRect(0, 0, w, h);
  backdrop(g, w, h);  // gaps aren't shaded here, where they'd cover the other series: the lines break
  const [vmin, vmax] = visibleRange(p);
  const yOf = v => h - (v - vmin) / (vmax - vmin) * h;
  g.font = "11px system-ui, sans-serif"; g.fillStyle = css("--muted"); g.textBaseline = "middle";
  const step = niceStep(vmax - vmin, 4);
  for (let v = Math.ceil(vmin / step) * step; v <= vmax; v += step) {
    const y = Math.round(yOf(v)) + 0.5;
    g.strokeStyle = Math.abs(v) < step / 2 ? css("--axis") : css("--grid");  // zero: the baseline
    g.lineWidth = 1;
    g.beginPath(); g.moveTo(0, y); g.lineTo(w, y); g.stroke();
    g.fillText(fmt(+v.toPrecision(6)), 3, y - 7);
  }
  for (const s of p.series) {
    const t = s.t, v = s.v, hold = s.hold;
    let i = Math.max(0, lastAtOrBefore(t, view[0]));
    const end = Math.min(t.length - 1, lastAtOrBefore(t, view[1]) + 1);
    const path = new Path2D();
    let open = false;
    const to = (x, y) => { if (open) path.lineTo(x, y); else { path.moveTo(x, y); open = true; } };
    if (end - i > 2 * w) {  // zoomed out: each pixel column's frames as their first, range and last value
      let px = null, first = 0, mn = 0, mx = 0, last = 0;
      const flush = () => {
        if (px === null) return;
        const x = px + 0.5;
        to(x, yOf(first)); to(x, yOf(mn)); to(x, yOf(mx)); to(x, yOf(last)); to(x + 1, yOf(last));
        px = null;
      };
      for (; i <= end; i++) {
        if (v[i] === null) { flush(); open = false; continue; }
        if (i > 0 && t[i] - t[i - 1] > hold) { flush(); open = false; }
        const q = Math.floor(xOf(t[i], w));
        if (q !== px) { flush(); px = q; first = mn = mx = last = v[i]; }
        else { mn = Math.min(mn, v[i]); mx = Math.max(mx, v[i]); last = v[i]; }
      }
      flush();
    } else {  // a step per frame
      for (; i <= end; i++) {
        if (v[i] === null) { open = false; continue; }
        const y = yOf(v[i]), next = i + 1 < t.length ? t[i + 1] : t[i];
        to(xOf(t[i], w), y);
        if (next - t[i] > hold) { to(xOf(t[i] + hold / 5, w), y); open = false; }
        else to(xOf(next, w), y);
      }
    }
    g.strokeStyle = css(s.color); g.lineWidth = 2; g.lineJoin = "round";
    g.stroke(path);
    const first = Math.max(0, lastAtOrBefore(t, view[0])), shown = end - first + 1;
    if (shown * DENSE < w) {  // zoomed in: a dot per frame, the samples behind the steps
      g.fillStyle = css(s.color);
      for (let j = first; j <= end; j++) {
        if (v[j] !== null) { g.beginPath(); g.arc(xOf(t[j], w), yOf(v[j]), 2, 0, 2 * Math.PI); g.fill(); }
      }
    }
  }
  cursorLine(g, w, h);
  if (cursor === null) return;
  for (const s of p.series) {  // the frame each value is read from: a dot, ringed in the surface
    const i = frameAt(s, cursor);
    if (i < 0 || s.v[i] === null) continue;
    g.beginPath(); g.arc(xOf(s.t[i], w), yOf(s.v[i]), 4, 0, 2 * Math.PI);
    g.fillStyle = css(s.color); g.fill();
    g.lineWidth = 2; g.strokeStyle = css("--surface"); g.stroke();
  }
}

function drawLanes(p) {
  const [g, w, h] = setup(p.canvas);
  g.clearRect(0, 0, w, h);
  backdrop(g, w, h);
  g.font = "11px system-ui, sans-serif"; g.textBaseline = "middle";
  p.series.forEach((s, k) => {
    const y = k * LANE;
    g.strokeStyle = css("--grid"); g.lineWidth = 1;
    g.beginPath(); g.moveTo(0, y + LANE - 0.5); g.lineTo(w, y + LANE - 0.5); g.stroke();
    shadeGaps(g, s, w, y, LANE - 1);
    const hasNames = Object.keys(s.labels).length > 0;
    for (const [a, b, v] of s.runs) {
      if (v === null || (v === 0 && !hasNames)) continue;
      const xa = xOf(a, w), xb = xOf(b, w);
      if (xb < 0 || xa > w) continue;
      g.fillStyle = css("--s1"); g.globalAlpha = v === 0 ? 0.08 : 0.35;
      g.fillRect(xa, y + 3, Math.max(1, xb - xa), LANE - 7);
      g.globalAlpha = 1;
      const text = named(s, v);
      if ((hasNames || v !== 1) && xb - xa > g.measureText(text).width + 6) {
        g.fillStyle = css("--ink"); g.fillText(text, Math.max(xa, 0) + 3, y + LANE / 2 - 1);
      }
    }
    const first = Math.max(0, lastAtOrBefore(s.t, view[0])), end = lastAtOrBefore(s.t, view[1]) + 1;
    if ((end - first) * DENSE < w) {  // zoomed in: a tick per frame along the lane's foot
      g.strokeStyle = css("--muted"); g.lineWidth = 1;
      for (let j = first; j < Math.min(end + 1, s.t.length); j++) {
        const x = Math.round(xOf(s.t[j], w)) + 0.5;
        g.beginPath(); g.moveTo(x, y + LANE - 5); g.lineTo(x, y + LANE - 1); g.stroke();
      }
    }
    const i = cursor === null ? -1 : frameAt(s, cursor);
    if (i >= 0) {  // the frame read at the cursor
      g.beginPath(); g.arc(xOf(s.t[i], w), y + LANE / 2 - 1, 4, 0, 2 * Math.PI);
      g.fillStyle = css("--ink"); g.fill();
      g.lineWidth = 2; g.strokeStyle = css("--surface"); g.stroke();
    }
  });
  cursorLine(g, w, h);
}

function drawAxis() {
  document.getElementById("axis-gutter").style.width = LABELS_W + "px";
  const [g, w, h] = setup(axis);
  g.clearRect(0, 0, w, h);
  g.fillStyle = css("--muted"); g.strokeStyle = css("--axis"); g.font = "11px system-ui, sans-serif";
  g.textBaseline = "alphabetic";
  const [xs, step] = timeTicks(w);
  for (const x of xs) {
    const px = Math.round(xOf(x, w)) + 0.5;
    g.beginPath(); g.moveTo(px, h - 6); g.lineTo(px, h); g.stroke();  // ticks point down, into the panels
    const label = timeLabel(x, step);
    if (px + 3 + g.measureText(label).width <= w) g.fillText(label, px + 3, h - 8);  // whole, or not at all
  }
  g.strokeStyle = css("--axis");
  g.beginPath(); g.moveTo(0, h - 0.5); g.lineTo(w, h - 0.5); g.stroke();
}

function where(x) {  // the segment at x, x within it, and the stop it is in
  let at = null;
  for (const s of segments) if (s.t <= x) at = s;
  let text = at ? " · seg " + at.n + " +" + (x - at.t).toFixed(2) + " (" + at.name + ")" : "";
  stops.forEach((st, k) => { if (x >= st.t0 && x <= st.t1) text += " · in stop " + (k + 1); });
  return text;
}

function draw() {
  for (const p of panels) p.kind === "lines" ? drawLines(p) : drawLanes(p);
  drawAxis();
  const readout = document.getElementById("readout");
  readout.textContent = cursor === null ? "hover a panel to read every value at that time; click to lock it"
    : (locked !== null ? "locked at " : "t = ") + cursor.toFixed(3) + " s" + where(cursor)
      + (locked !== null && pointer !== null ? " · pointer " + ((pointer - locked) >= 0 ? "+" : "")
         + ((pointer - locked) * 1000).toFixed(0) + " ms" : "")
      + (locked !== null ? " · click it again or Esc to unlock" : " · click to lock");
  for (const p of panels) for (const s of p.series) {
    const i = cursor === null ? -1 : frameAt(s, cursor);
    s.valueEl.textContent = cursor === null ? "" : i < 0 ? "-" : named(s, s.v[i]);
    s.atEl.textContent = i < 0 ? "" : "@ " + s.t[i].toFixed(3) + " s";  // which frame: its time
  }
}

let raf = 0;
const redraw = () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; draw(); }); };
const timeAt = (e, c) => {
  const r = c.getBoundingClientRect();
  return view[0] + (e.clientX - r.left) / r.width * (view[1] - view[0]);
};
let drag = null;
for (const c of [...panels.map(p => p.canvas), axis]) {
  c.addEventListener("wheel", e => {
    e.preventDefault();
    const x = timeAt(e, c), k = Math.exp(e.deltaY * 0.002);
    let a = x - (x - view[0]) * k, b = x + (view[1] - x) * k;
    if (b - a > full[1] - full[0]) { a = full[0]; b = full[1]; }
    if (b - a < 0.05) return;
    view = [a, b]; redraw();
  }, { passive: false });
  c.addEventListener("mousedown", e => {
    drag = { x: e.clientX, view: view.slice(), w: c.getBoundingClientRect().width, at: timeAt(e, c), moved: false };
  });
  c.addEventListener("mousemove", e => { pointer = timeAt(e, c); cursor = locked ?? pointer; redraw(); });
  c.addEventListener("mouseleave", () => { pointer = null; cursor = locked; redraw(); });
  c.addEventListener("dblclick", () => { view = full.slice(); redraw(); });
}
window.addEventListener("mousemove", e => {
  if (!drag) return;
  if (Math.abs(e.clientX - drag.x) > 3) drag.moved = true;
  const dt = (e.clientX - drag.x) / drag.w * (drag.view[1] - drag.view[0]);
  view = [drag.view[0] - dt, drag.view[1] - dt]; redraw();
});
window.addEventListener("mouseup", () => {
  if (drag && !drag.moved) {  // a click, not a pan: lock the time there, or unlock it clicking the locked line
    const onLock = locked !== null && Math.abs(locked - drag.at) / (view[1] - view[0]) * drag.w <= 5;
    locked = onLock ? null : drag.at;
    cursor = locked ?? pointer;
    redraw();
  }
  drag = null;
});
window.addEventListener("keydown", e => {
  if (e.key === "Escape") { locked = null; cursor = pointer; redraw(); }
});
window.addEventListener("resize", redraw);
draw();
</script>
</body>
</html>
"""
