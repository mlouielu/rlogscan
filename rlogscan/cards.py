"""The stopgo page: a summary table, then a card per stop, in one self-contained HTML file.

  html = page(title, summary, cards, notes)

summary is {"columns": [...], "rows": [{"cells": [...], "bad": [...]}]}, a row per card. A card is
{"sentence", "position", "flags", "milestones": [{"t", "dt", "what", "who", "bad"}], "charts": [...]}, and a chart
{"name", "anchor", "offset", "a", "b", "marks": [{"n", "t", "label", "bad"}], "groups": [{"group", "rows":
[{"label", "raw", "kind", "t", "v", "hold", "labels", "values"}]}]}, its times in seconds from its anchor. Rows are
"state" lanes (filled where not 0, each of the route's values its own colour, in a legend under the chart, named by
their value table), "line" rows (their own y range) or "events" (a dot per frame, named). Changes too close to
draw apart are a striped span with their count.

On a chart the cursor reads every row (the last frame at or before it, its time beside the value); a click locks
that time for the card's charts (offset is each chart's anchor from the standstill), so it stays while scrolling,
and a click on the locked line or Esc unlocks it; a drag measures the time between two points; the wheel zooms
within the chart's window (zoomed in, every frame is marked), shift + wheel pans, a double click resets; j and k go
to the next and previous card. Nothing is loaded from outside the page.
"""
import html as _html
import json


def page(title: str, summary: dict, cards: list[dict], notes: list[str], segments: list[dict] = ()) -> str:
  """segments: {"n", "t"}, each segment's number and start in route time, for the readouts' absolute positions"""
  data = {"summary": summary, "cards": cards, "notes": notes, "segments": list(segments)}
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
  --axis: #c3c2b7; --border: rgba(11,11,11,0.10); --bad: #d03b3b; --mark: #52514e; --fill: #2a78d6;
  --line: #2a78d6; --measure: #eb6834; --band: #f0efea; --divider: #c3c2b7;
  --s1: #2a78d6; --s2: #eb6834; --s3: #1baf7a; --s4: #eda100; --s5: #e87ba4; --s6: #008300; --s7: #6250d6;
  --s8: #e34948;
}
@media (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) {
    color-scheme: dark;
    --page: #0d0d0d; --surface: #1a1a19; --ink: #f0efec; --ink-2: #c3c2b7; --muted: #898781; --grid: #2c2c2a;
    --axis: #383835; --border: rgba(255,255,255,0.10); --mark: #c3c2b7; --fill: #3987e5; --line: #3987e5;
    --measure: #d95926; --band: #232321; --divider: #45443f;
    --s1: #3987e5; --s2: #d95926; --s3: #199e70; --s4: #c98500; --s5: #d55181; --s6: #008300; --s7: #9085e9;
    --s8: #e66767;
  }
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --page: #0d0d0d; --surface: #1a1a19; --ink: #f0efec; --ink-2: #c3c2b7; --muted: #898781; --grid: #2c2c2a;
  --axis: #383835; --border: rgba(255,255,255,0.10); --mark: #c3c2b7; --fill: #3987e5; --line: #3987e5;
  --measure: #d95926; --band: #232321; --divider: #45443f;
  --s1: #3987e5; --s2: #d95926; --s3: #199e70; --s4: #c98500; --s5: #d55181; --s6: #008300; --s7: #9085e9;
  --s8: #e66767;
}
* { box-sizing: border-box; }
body { margin: 0; padding: 16px; background: var(--page); color: var(--ink);
       font: 13px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; }
h1 { font-size: 17px; margin: 0 0 2px; }
.hint, .note { color: var(--ink-2); }
.hint { margin-bottom: 12px; }
.box { background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 10px 14px;
       margin-bottom: 14px; }
table { border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { text-align: left; padding: 3px 14px 3px 0; white-space: nowrap; vertical-align: top; }
th { color: var(--ink-2); font-weight: 500; border-bottom: 1px solid var(--grid); }
td.num, th.num { text-align: right; }
.bad { color: var(--bad); font-weight: 600; }
#summary tbody tr { cursor: pointer; }
#summary tbody tr:hover { background: color-mix(in srgb, var(--fill) 10%, transparent); }
.summary { overflow-x: auto; }
.card h2 { font-size: 15px; margin: 0 0 6px; font-weight: 600; line-height: 1.5; }
.card.current { outline: 2px solid color-mix(in srgb, var(--fill) 60%, transparent); }
.position { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: var(--ink-2); }
button.copy { font: inherit; font-size: 11px; margin-left: 6px; padding: 0 6px; border-radius: 4px; cursor: pointer;
              border: 1px solid var(--border); background: var(--page); color: var(--ink-2); }
.flags { margin: 6px 0 10px; display: flex; flex-wrap: wrap; gap: 6px; }
.flag { border: 1px solid color-mix(in srgb, var(--bad) 45%, transparent); color: var(--bad); border-radius: 10px;
        padding: 0 8px; font-size: 12px; }
.flag::before { content: "⚠ "; }
.columns { display: flex; gap: 18px; flex-wrap: wrap; align-items: flex-start; }
.milestones { flex: none; }
.milestones td.who { color: var(--ink-2); }
tr.badrow td.what { color: var(--bad); font-weight: 600; }
.charts { flex: 1; min-width: 640px; }
.chart { margin-bottom: 12px; }
.chart h3 { font-size: 13px; margin: 0 0 2px; }
.chart h3 .anchor { color: var(--ink-2); font-weight: 400; }
.readout { color: var(--ink-2); font-variant-numeric: tabular-nums; min-height: 1.45em; }
.plot { display: flex; }
.labels { width: 270px; flex: none; }
.labels div { display: flex; gap: 6px; white-space: nowrap; overflow: hidden; padding-right: 6px; }
.labels .group { font-weight: 600; color: var(--ink-2); font-size: 11px; text-transform: uppercase;
                 letter-spacing: 0.04em; align-items: flex-end; }
.labels .grp { display: block; padding: 0 0 0 6px; box-shadow: inset 0 1px 0 var(--divider); }  /* inset: no height */
.labels .grp.alt { background: var(--band); }
.labels .value { margin-left: auto; font-weight: 600; font-variant-numeric: tabular-nums; }
.labels .at { color: var(--muted); font-size: 11px; font-variant-numeric: tabular-nums; min-width: 6.5ch;
              text-align: right; }
.labels .swatch { width: 10px; height: 10px; border-radius: 2px; align-self: center; flex: none; }
.legend { display: flex; flex-wrap: wrap; gap: 2px 16px; margin: 4px 0 0 270px; font-size: 11px; color: var(--ink-2); }
.legend span { white-space: nowrap; }
.legend i { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin: 0 3px 0 6px;
            vertical-align: -1px; }
canvas { flex: 1; min-width: 0; display: block; cursor: crosshair; }
</style>
</head>
<body>
<h1>__TITLE__</h1>
<div class="hint">A card per stop: its sentence, the milestones (time from standstill), and the stop and the launch
charted from their moment. On a chart, hover reads every row (the frame read, and its time); click locks that time
on the card's charts (click the line again or Esc to unlock); drag measures between two points; wheel zooms,
shift + wheel pans, double click resets. A striped, framed span with a count (×17): a state flickering faster
than the chart can draw; hover it for its values, or zoom in. j / k: next / previous stop. Red: late, missing, or
wrong.</div>
<div class="box summary" id="summary"></div>
<div id="cards"></div>
<div id="notes"></div>
<script>
const DATA = __DATA__;
const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const fmt = v => v === null || v === undefined ? "-"
  : Number.isInteger(v) ? String(v) : v.toPrecision(4).replace(/\\.?0+$/, "");
const signed = x => (x >= 0 ? "+" : "") + x.toFixed(2) + " s";
const SEGMENTS = DATA.segments || [];
function placed(ch, x) {  // a chart's time as a position to quote: seg N +s · route s, as the cards' tops give it
  const t = ch.base + x;
  let at = null;
  for (const s of SEGMENTS) if (s.t <= t + 1e-9) at = s;
  return " (" + (at ? "seg " + at.n + " +" + (t - at.t).toFixed(2) + " · " : "") + t.toFixed(2) + " s)";
}
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function lastAtOrBefore(t, x) {
  let a = 0, b = t.length;
  while (a < b) { const m = (a + b) >> 1; if (t[m] <= x) a = m + 1; else b = m; }
  return a - 1;
}
const named = (row, v) => v === null || v === undefined ? "-" : (row.labels[String(v)] ?? fmt(v));
const tint = slot => {  // a state value's fill, hatched from the 4th, as on the canvas
  const c = "color-mix(in srgb, var(--s" + slot + ") 55%, var(--surface))";
  return slot > 3 ? "repeating-linear-gradient(-45deg, var(--s" + slot + ") 0 1.5px, " + c + " 1.5px 5px)" : c;
};
function frameAt(row, x) {
  const i = lastAtOrBefore(row.t, x);
  return i < 0 || x - row.t[i] > row.hold ? -1 : i;
}

// ***** summary *****
const summary = DATA.summary, cardEls = [];
{
  const table = el("table"), head = el("tr");
  for (const c of ["#", ...summary.columns]) head.appendChild(el("th", null, c));
  const thead = el("thead"); thead.appendChild(head);
  const tbody = el("tbody");
  summary.rows.forEach((r, k) => {
    const tr = el("tr");
    tr.appendChild(el("td", null, String(k + 1)));
    r.cells.forEach((c, j) => tr.appendChild(el("td", r.bad[j] ? "bad" : null, c)));
    tr.addEventListener("click", () => go(k));
    tbody.appendChild(tr);
  });
  table.append(thead, tbody);
  document.getElementById("summary").append(el("div", "note", "the stops, compared: click one to go to its card"),
                                            table);
}

// ***** cards *****
const ROW_H = { state: 20, events: 20, line: 40 }, GROUP_H = 18, MARKS_H = 42, AXIS_H = 20;
const charts = [], states = [];
DATA.cards.forEach((card, k) => {
  const box = el("div", "box card");
  box.appendChild(el("h2", null, card.sentence));
  const pos = el("div", "position", card.position);
  const copy = el("button", "copy", "copy");
  copy.addEventListener("click", () => {
    navigator.clipboard?.writeText(card.position).then(() => { copy.textContent = "copied"; }).catch(() => {});
  });
  pos.appendChild(copy);
  box.appendChild(pos);
  if (card.where) box.appendChild(el("div", "position", card.where));
  if (card.flags.length) {
    const flags = el("div", "flags");
    for (const f of card.flags) flags.appendChild(el("span", "flag", f));
    box.appendChild(flags);
  }
  const columns = el("div", "columns");
  const ms = el("div", "milestones");
  const table = el("table"), head = el("tr");
  for (const [c, cls] of [["#", "num"], ["from standstill", "num"], ["after previous", "num"], ["milestone"],
                          ["who"]]) {
    head.appendChild(el("th", cls || null, c));
  }
  const thead = el("thead"); thead.appendChild(head);
  const tbody = el("tbody");
  card.milestones.forEach((m, n) => {
    const tr = el("tr", m.bad ? "badrow" : null);
    const dt = m.dt === null ? "" : "+" + m.dt.toFixed(3) + " s";
    tr.append(el("td", "num", String(n + 1)), el("td", "num", signed(m.t)), el("td", "num", dt),
              el("td", "what", m.what), el("td", "who", m.who));
    tbody.appendChild(tr);
  });
  table.append(thead, tbody);
  ms.appendChild(table);
  const chartsBox = el("div", "charts");
  const state = { locked: null, charts: [] };  // the card's locked time, from its standstill: shared by its charts
  states.push(state);
  for (const ch of card.charts) {
    ch.base = (card.t0 ?? 0) + ch.offset;  // the chart's 0 in route time, for the readout's positions
    chartsBox.appendChild(buildChart(ch, state));
  }
  columns.append(ms, chartsBox);
  box.appendChild(columns);
  document.getElementById("cards").appendChild(box);
  cardEls.push(box);
});
for (const n of DATA.notes) document.getElementById("notes").appendChild(el("div", "note", n));

function buildChart(ch, state) {
  const wrap = el("div", "chart");
  const h3 = el("h3", null, ch.name);
  h3.appendChild(el("span", "anchor", " · seconds from " + ch.anchor));
  wrap.appendChild(h3);
  ch.readout = el("div", "readout", "hover to read every row · drag to measure");
  wrap.appendChild(ch.readout);
  const plot = el("div", "plot"), labels = el("div", "labels");
  labels.appendChild(Object.assign(el("div"), { style: "height:" + MARKS_H + "px" }));
  let y = MARKS_H;
  ch.layout = [];
  ch.groups.forEach((g, k) => {  // each group its own block, every other one banded, a divider on top of each
    const block = el("div", "grp" + (k % 2 ? " alt" : ""));
    const gh = el("div", "group", g.group); gh.style.height = GROUP_H + "px"; block.appendChild(gh);
    labels.appendChild(block);
    const L = { group: g.group, y, k };
    ch.layout.push(L);
    y += GROUP_H;
    for (const r of g.rows) {
      if (r.hold === null) r.hold = Infinity;
      const h = ROW_H[r.kind];
      const line = el("div"); line.style.height = h + "px"; line.style.lineHeight = h + "px";
      line.title = r.raw;
      r.valueEl = el("span", "value", ""); r.atEl = el("span", "at", ""); r.swatchEl = el("span", "swatch");
      line.append(el("span", null, r.label), r.valueEl, r.swatchEl, r.atEl);
      r.slot = {};  // a state's value to its colour, by its place among the route's values
      r.values.forEach((val, k) => { r.slot[String(val)] = k + 1; });
      block.appendChild(line);
      r.y = y; r.h = h;
      if (r.kind === "line") {
        let lo = Infinity, hi = -Infinity;
        for (const v of r.v) if (v !== null) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
        if (!isFinite(lo)) { lo = 0; hi = 1; }
        if (r.zero !== false) { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
        if (hi - lo < 1e-9) hi = lo + 1;
        r.range = [lo, hi];
      }
      y += h;
    }
    L.h = y - L.y;
  });
  ch.height = y + AXIS_H;
  ch.canvas = el("canvas"); ch.canvas.style.height = ch.height + "px";
  plot.append(labels, ch.canvas);
  wrap.appendChild(plot);
  const legend = el("div", "legend");  // the colours of every state with more than one
  for (const g of ch.groups) for (const r of g.rows) {
    if (r.values.length < 2) continue;
    const item = el("span", null, r.label + ":");
    for (const val of r.values) {
      const sw = el("i"); sw.style.background = tint(r.slot[String(val)]);
      item.append(sw, document.createTextNode(named(r, val)));
    }
    legend.appendChild(item);
  }
  if (legend.childElementCount) wrap.appendChild(legend);
  ch.hover = null; ch.drag = null; ch.down = null; ch.state = state;
  state.charts.push(ch);
  const timeAt = e => {
    const r = ch.canvas.getBoundingClientRect();
    return ch.a + (e.clientX - r.left) / r.width * (ch.b - ch.a);
  };
  const pxPerS = () => ch.canvas.getBoundingClientRect().width / (ch.b - ch.a);
  ch.canvas.addEventListener("mousemove", e => {
    ch.hover = timeAt(e);
    if (ch.down && Math.abs(e.clientX - ch.down.x) > 3) ch.drag = [ch.down.t, ch.hover];  // a drag: measuring
    draw(ch);
  });
  ch.canvas.addEventListener("mouseleave", () => { ch.hover = null; draw(ch); });
  // the wheel zooms around the pointer, shift + wheel (or a sideways swipe) pans, a double click resets; all within
  // the chart's own window, the only data the card carries
  ch.a0 = ch.a; ch.b0 = ch.b;
  ch.canvas.addEventListener("wheel", e => {
    e.preventDefault();
    const span = ch.b - ch.a, full = ch.b0 - ch.a0, x = timeAt(e);
    let a, b;
    if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
      const d = (e.shiftKey ? e.deltaY || e.deltaX : e.deltaX) / ch.canvas.getBoundingClientRect().width * span;
      a = ch.a + d; b = ch.b + d;
    } else {
      const k = Math.exp(e.deltaY * 0.002);
      a = x - (x - ch.a) * k; b = x + (ch.b - x) * k;
    }
    if (b - a >= full) { a = ch.a0; b = ch.b0; }
    if (b - a < 0.02) return;  // 20 ms across: as far in as frames are apart
    if (a < ch.a0) { b += ch.a0 - a; a = ch.a0; }
    if (b > ch.b0) { a -= b - ch.b0; b = ch.b0; }
    ch.a = a; ch.b = b; ch.hover = timeAt(e);
    draw(ch);
  }, { passive: false });
  ch.canvas.addEventListener("dblclick", () => { ch.a = ch.a0; ch.b = ch.b0; draw(ch); });
  ch.canvas.addEventListener("mousedown", e => { ch.down = { x: e.clientX, t: timeAt(e) }; });
  window.addEventListener("mouseup", () => {
    if (!ch.down) return;
    if (ch.drag) {
      ch.measured = Math.abs(ch.drag[1] - ch.drag[0]) > 0.001 ? ch.drag.slice() : null;
    } else {  // a click: lock the time there, or unlock it when clicking the locked line
      const at = ch.down.t + ch.offset;
      const onLock = state.locked !== null && Math.abs(state.locked - at) * pxPerS() <= 5;
      state.locked = onLock ? null : at;
    }
    ch.drag = null; ch.down = null;
    for (const c of state.charts) draw(c);
  });
  charts.push(ch);
  return wrap;
}

// ***** drawing *****
function setup(c) {
  const r = c.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  c.width = Math.max(1, Math.round(r.width * dpr)); c.height = Math.max(1, Math.round(r.height * dpr));
  const g = c.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0);
  return [g, r.width, r.height];
}
function niceStep(span, n) {
  const raw = span / n, p = Math.pow(10, Math.floor(Math.log10(raw)));
  for (const m of [1, 2, 5, 10]) if (m * p >= raw) return m * p;
  return 10 * p;
}

function draw(ch) {
  const [g, w, h] = setup(ch.canvas);
  const xOf = x => (x - ch.a) / (ch.b - ch.a) * w;
  const bottom = h - AXIS_H;
  g.clearRect(0, 0, w, h);
  g.font = "11px system-ui, sans-serif";
  // time gridlines and axis, seconds from the anchor
  const step = niceStep(ch.b - ch.a, Math.max(2, Math.floor(w / 80)));
  g.strokeStyle = css("--grid"); g.lineWidth = 1; g.fillStyle = css("--muted"); g.textBaseline = "alphabetic";
  for (let x = Math.ceil(ch.a / step) * step; x <= ch.b + 1e-9; x += step) {
    const px = Math.round(xOf(x)) + 0.5;
    g.beginPath(); g.moveTo(px, MARKS_H); g.lineTo(px, bottom); g.stroke();
    const label = (x > 1e-9 ? "+" : "") + fmt(+x.toFixed(3)) + " s";
    if (px + 3 + g.measureText(label).width <= w) g.fillText(label, px + 3, h - 5);
  }
  g.strokeStyle = css("--axis");
  g.beginPath(); g.moveTo(0, bottom + 0.5); g.lineTo(w, bottom + 0.5); g.stroke();
  // group bands: every other group tinted, a divider on top of each, as in the label column
  for (const L of ch.layout) {
    if (L.k % 2) { g.fillStyle = css("--band"); g.fillRect(0, L.y, w, L.h); }
    g.strokeStyle = css("--divider"); g.lineWidth = 1;
    g.beginPath(); g.moveTo(0, L.y + 0.5); g.lineTo(w, L.y + 0.5); g.stroke();
  }
  // rows
  for (const grp of ch.groups) for (const r of grp.rows) drawRow(g, r, w, xOf);
  // milestones: a line through every row, numbered as in the table, the numbers staggered over three levels
  const ends = [-Infinity, -Infinity, -Infinity];
  for (const m of ch.marks) {
    const px = Math.round(xOf(m.t)) + 0.5;
    if (px < 0 || px > w) continue;
    g.strokeStyle = m.bad ? css("--bad") : css("--mark"); g.globalAlpha = m.bad ? 0.8 : 0.45; g.lineWidth = 1;
    g.setLineDash(m.bad ? [] : [4, 3]);
    g.beginPath(); g.moveTo(px, MARKS_H - 4); g.lineTo(px, bottom); g.stroke();
    g.setLineDash([]); g.globalAlpha = 1;
    const text = String(m.n), tw = g.measureText(text).width;
    let level = ends.findIndex(e => px - tw / 2 > e + 2);
    if (level < 0) level = ends.indexOf(Math.min(...ends));
    ends[level] = px + tw / 2;
    g.fillStyle = m.bad ? css("--bad") : css("--ink-2"); g.textBaseline = "alphabetic";
    g.font = "600 11px system-ui, sans-serif";
    g.fillText(text, Math.max(0, Math.min(px - tw / 2, w - tw)), 11 + level * 12);  // whole, at the edges too
    g.font = "11px system-ui, sans-serif";
  }
  // measurement
  const span = ch.drag || ch.measured;
  if (span) {
    const [p, q] = [xOf(Math.min(...span)), xOf(Math.max(...span))];
    g.fillStyle = css("--measure"); g.globalAlpha = 0.15; g.fillRect(p, MARKS_H, q - p, bottom - MARKS_H);
    g.globalAlpha = 1; g.strokeStyle = css("--measure");
    for (const x of [p, q]) { g.beginPath(); g.moveTo(x, MARKS_H); g.lineTo(x, bottom); g.stroke(); }
  }
  // the locked time (the card's, in this chart's frame), the pointer, and every row's frame at the one read
  const locked = ch.state.locked === null ? null : ch.state.locked - ch.offset;
  const lockedHere = locked !== null && locked >= ch.a && locked <= ch.b;
  if (lockedHere) {
    const px = Math.round(xOf(locked)) + 0.5;
    g.strokeStyle = css("--ink"); g.lineWidth = 2;
    g.beginPath(); g.moveTo(px, MARKS_H - 6); g.lineTo(px, bottom); g.stroke(); g.lineWidth = 1;
    g.fillStyle = css("--ink"); g.beginPath();  // a pin head on the locked line
    g.moveTo(px - 5, MARKS_H - 10); g.lineTo(px + 5, MARKS_H - 10); g.lineTo(px, MARKS_H - 4); g.fill();
  }
  if (ch.hover !== null) {
    const px = Math.round(xOf(ch.hover)) + 0.5;
    g.strokeStyle = css("--ink"); g.globalAlpha = locked === null ? 0.7 : 0.55;
    g.setLineDash(locked === null ? [] : [3, 3]);
    g.beginPath(); g.moveTo(px, MARKS_H); g.lineTo(px, bottom); g.stroke(); g.globalAlpha = 1; g.setLineDash([]);
  }
  ch.cursor = locked !== null ? (lockedHere ? locked : null) : ch.hover;  // the time read: locked wins
  for (const grp of ch.groups) for (const r of grp.rows) {
    const i = ch.cursor === null ? -1 : frameAt(r, ch.cursor);
    r.valueEl.textContent = ch.cursor === null ? "" : i < 0 ? "no frames" : named(r, r.v[i]);
    r.atEl.textContent = i < 0 ? "" : signed(r.t[i]);
    const slot = i < 0 ? undefined : r.slot[String(r.v[i])];
    r.swatchEl.style.background = slot ? tint(slot) : "transparent";
    if (i >= 0 && r.v[i] !== null && r.kind !== "events") {
      const x = xOf(r.t[i]);
      const y = r.kind === "line" ? lineY(r, r.v[i]) : r.y + r.h / 2;
      g.beginPath(); g.arc(x, y, 3.5, 0, 2 * Math.PI); g.fillStyle = css("--ink"); g.fill();
      g.lineWidth = 2; g.strokeStyle = css("--surface"); g.stroke();
    }
  }
  let text = locked !== null
    ? (lockedHere ? "locked at " : "locked outside this chart, at ") + signed(locked) + placed(ch, locked)
      + (ch.hover !== null ? " · pointer " + signed(ch.hover) + placed(ch, ch.hover) + " (" +
         ((ch.hover - locked) >= 0 ? "+" : "")
         + ((ch.hover - locked) * 1000).toFixed(0) + " ms)" : "") + " · click the line or Esc to unlock"
    : ch.cursor === null ? "hover to read every row · click to lock the time · drag to measure · wheel to zoom"
    : "at " + signed(ch.cursor) + placed(ch, ch.cursor) + " · click to lock";
  if (ch.cursor !== null) {  // a milestone line within 4 px: name it
    const near = ch.marks.filter(m => Math.abs(xOf(m.t) - xOf(ch.cursor)) <= 4);
    if (near.length) text += " · " + near.map(m => m.n + " " + m.label + " (" + signed(m.t) + ")").join(", ");
    const x = xOf(ch.cursor);  // a flicker span under the cursor: what it went through
    for (const grp of ch.groups) for (const r of grp.rows) for (const f of r.flickers || []) {
      if (x < f.p - 3 || x > f.q + 3) continue;
      text += " · " + r.label + " flickers: " + f.n + " changes in " + ((f.b - f.a) * 1000).toFixed(0) + " ms (" +
        signed(f.a) + " to " + signed(f.b) + "), " + f.vals.map(val => named(r, val)).join(" / ") +
        " · zoom in to see each";
    }
  }
  if (span) text += " · measured " + (Math.abs(span[1] - span[0]) * 1000).toFixed(0) + " ms (" +
    signed(Math.min(...span)) + " to " + signed(Math.max(...span)) + ")";
  ch.readout.textContent = text;
}

function lineY(r, v) {
  const [lo, hi] = r.range;
  return r.y + r.h - 3 - (v - lo) / (hi - lo) * (r.h - 6);
}

function drawRow(g, r, w, xOf) {
  g.strokeStyle = css("--grid"); g.lineWidth = 1;
  g.beginPath(); g.moveTo(0, r.y + r.h - 0.5); g.lineTo(w, r.y + r.h - 0.5); g.stroke();
  const t = r.t, v = r.v, hasNames = Object.keys(r.labels).length > 0;
  if (r.kind === "events") {
    for (let i = 0; i < t.length; i++) {
      const x = xOf(t[i]);
      if (x < -50 || x > w) continue;
      const keep = v[i] === 3;  // a keep-alive: a small tick, the rest named
      g.fillStyle = keep ? css("--muted") : css("--ink");
      g.beginPath(); g.arc(x, r.y + r.h / 2, keep ? 2 : 3.5, 0, 2 * Math.PI); g.fill();
      if (!keep) { g.textBaseline = "middle"; g.fillText(named(r, v[i]), x + 6, r.y + r.h / 2); }
    }
    return;
  }
  // runs of a held value, broken where frames stop for longer than the row's hold
  const runs = [];
  for (let i = 0; i < t.length; i++) {
    if (v[i] === null) continue;
    const next = i + 1 < t.length ? t[i + 1] : t[i];
    const end = next - t[i] > r.hold ? t[i] + Math.min(r.hold, 1) / 5 : next;
    const last = runs[runs.length - 1];
    if (last && last[2] === v[i] && Math.abs(last[1] - t[i]) < 1e-9 && r.kind === "state") last[1] = end;
    else runs.push([t[i], end, v[i], next - t[i] > r.hold]);
  }
  if (r.kind === "state") {
    g.textBaseline = "middle";
    for (const [a, b, val, gapAfter] of runs) {
      const xa = xOf(a), xb = xOf(b);
      if (xb < 0 || xa > w) continue;
      if (val !== 0 || hasNames) {
        const slot = r.slot[String(val)];
        g.fillStyle = val === 0 ? css("--muted") : slot ? css("--s" + slot) : css("--fill");
        g.globalAlpha = val === 0 ? 0.12 : slot ? 0.55 : 0.35;
        g.fillRect(xa, r.y + 3, Math.max(1, xb - xa), r.h - 7); g.globalAlpha = 1;
        if (slot > 3) hatch(g, xa, r.y + 3, Math.max(1, xb - xa), r.h - 7, css("--s" + slot));
      }
      const text = named(r, val);
      if ((hasNames || (val !== 0 && val !== 1)) && xb - xa > g.measureText(text).width + 6) {
        g.fillStyle = css("--ink"); g.fillText(text, Math.max(xa, 0) + 3, r.y + r.h / 2 - 1);
      }
    }
    flickers(g, r, w, xOf);
    frameMarks(g, r, w, xOf);
    return;
  }
  g.strokeStyle = css("--line"); g.lineWidth = 1.5; g.beginPath();
  let open = false;
  for (const [a, b, val, gapAfter] of runs) {
    const y = lineY(r, val);
    if (open) g.lineTo(xOf(a), y); else { g.moveTo(xOf(a), y); open = true; }
    g.lineTo(xOf(b), y);
    if (gapAfter) open = false;
  }
  g.stroke();
  frameMarks(g, r, w, xOf);
  g.fillStyle = css("--muted"); g.textBaseline = "top";
  g.fillText(fmt(r.range[1]), 2, r.y + 1);
}

// changes closer than 4 px at this zoom can't be drawn apart: each such run of changes is one span, striped in the
// values it went through, at least 8 px wide and framed, its count beside it; zoomed in, it comes apart into its runs
function flickers(g, r, w, xOf) {
  const t = r.t, v = r.v, out = [];
  let c = null;
  for (let i = 1; i < t.length; i++) {
    if (v[i] === null || v[i - 1] === null || v[i] === v[i - 1]) continue;
    const x = xOf(t[i]);
    if (c && x - c.x1 < 4) { c.x1 = x; c.b = t[i]; c.n++; if (!c.vals.includes(v[i])) c.vals.push(v[i]); continue; }
    if (c && c.n > 1) out.push(c);
    c = { a: t[i], b: t[i], x0: x, x1: x, n: 1, vals: [v[i - 1], v[i]] };
  }
  if (c && c.n > 1) out.push(c);
  r.flickers = out;
  const top = r.y + 2, h = r.h - 5;
  for (const f of out) {
    const mid = (f.x0 + f.x1) / 2, half = Math.max(4, (f.x1 - f.x0) / 2);
    f.p = mid - half; f.q = mid + half;
    if (f.q < 0 || f.p > w) continue;
    for (let x = f.p, k = 0; x < f.q; x += 2, k++) {  // 2 px stripes, the values in turn
      const val = f.vals[k % f.vals.length], slot = r.slot[String(val)];
      g.fillStyle = val === 0 ? css("--muted") : slot ? css("--s" + slot) : css("--fill");
      g.fillRect(x, top, Math.min(2, f.q - x), h);
    }
    g.strokeStyle = css("--ink"); g.lineWidth = 1;
    g.strokeRect(Math.round(f.p) - 0.5, top - 0.5, Math.round(f.q - f.p) + 1, h + 1);
    g.font = "600 11px system-ui, sans-serif";  // the count, and the values when there is room
    let label = "×" + f.n + " " + f.vals.map(val => named(r, val)).join(f.vals.length === 2 ? " ⇄ " : " / ");
    if (f.q + g.measureText(label).width + 6 > w && f.p - g.measureText(label).width - 6 < 0) label = "×" + f.n;
    const tw = g.measureText(label).width, lx = f.q + tw + 6 <= w ? f.q + 3 : f.p - tw - 3;
    g.fillStyle = css("--surface"); g.fillRect(lx - 2, top, tw + 4, h);
    g.fillStyle = css("--ink"); g.textBaseline = "middle";
    g.fillText(label, lx, r.y + r.h / 2 - 1); g.font = "11px system-ui, sans-serif";
  }
}

// the 4th colour on: too close to another to tell apart alone, so also hatched at 45 degrees
function hatch(g, x, y, w, h, colour) {
  g.save(); g.beginPath(); g.rect(x, y, w, h); g.clip();
  g.strokeStyle = colour; g.lineWidth = 1.5; g.beginPath();
  for (let d = x - h; d < x + w; d += 5) { g.moveTo(d, y + h); g.lineTo(d + h, y); }
  g.stroke(); g.restore();
}

function frameMarks(g, r, w, xOf) {  // zoomed in past 6 px a frame: each frame a dot on a line, a tick on a lane
  const xs = [];
  for (let i = 0; i < r.t.length; i++) {
    const x = xOf(r.t[i]);
    if (x >= 0 && x <= w && r.v[i] !== null) xs.push([x, i]);
  }
  if (!xs.length || xs.length * 6 > w) return;
  g.fillStyle = css("--line"); g.strokeStyle = css("--muted"); g.lineWidth = 1;
  for (const [x, i] of xs) {
    if (r.kind === "line") { g.beginPath(); g.arc(x, lineY(r, r.v[i]), 2, 0, 2 * Math.PI); g.fill(); }
    else {
      const px = Math.round(x) + 0.5;
      g.beginPath(); g.moveTo(px, r.y + r.h - 5); g.lineTo(px, r.y + r.h - 1); g.stroke();
    }
  }
}

function drawAll() { for (const ch of charts) draw(ch); }
let current = -1;
function go(k) {
  if (k < 0 || k >= cardEls.length) return;
  current = k;
  cardEls.forEach((c, j) => c.classList.toggle("current", j === k));
  cardEls[k].scrollIntoView({ behavior: "smooth", block: "start" });
}
window.addEventListener("keydown", e => {
  if (e.key === "Escape") { for (const s of states) s.locked = null; drawAll(); }
  if (e.key === "j") go(Math.min(cardEls.length - 1, current + 1));
  if (e.key === "k") go(Math.max(0, current - 1));
});
window.addEventListener("resize", drawAll);
drawAll();
</script>
</body>
</html>
"""
