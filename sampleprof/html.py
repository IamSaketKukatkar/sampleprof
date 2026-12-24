"""The interactive flame graph: one self-contained HTML file.

Security model, because function names and file paths are attacker-controlled
text (anyone can name a function or a folder ``<script>...``):

* The page has no external resources at all. One inline ``<style>``, one
  inline ``<script>``; a Content-Security-Policy ``<meta>`` tag allows exactly
  those two by SHA-256 hash and nothing else (``default-src 'none'``). An
  injected script or style would not match a hash and would not run.
* Profile data travels as JSON in a ``<script type="application/json">`` data
  block, which browsers never execute. ``<``, ``>`` and ``&`` are written as
  ``\\uXXXX`` escapes so the data cannot close its own tag.
* The script puts text on the page only through ``textContent`` and
  ``title``; it never builds HTML from strings.
* The few values written straight into the HTML (the title) go through
  ``html.escape``.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
from typing import Any

from .analyze import Node, build_tree
from .diff import DiffResult, diff_tree
from .model import Profile
from .report import describe, diff_rows, top_rows

TABLE_ROWS = 100

_CSS = """
:root{color-scheme:light dark;--bg:#ffffff;--fg:#1a1a1a;--mut:#5f6368;--line:#d9dce1;--ctl:#f3f4f6}
@media (prefers-color-scheme:dark){:root{--bg:#16181c;--fg:#e8eaed;--mut:#a3a7ae;--line:#3a3d44;--ctl:#24272d}}
*{box-sizing:border-box}
body{margin:0;padding:16px;font:14px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--fg)}
h1{font-size:20px;margin:0 0 4px;overflow-wrap:anywhere}
h2{font-size:16px;margin:20px 0 6px}
.sub,.note{color:var(--mut);margin:0 0 6px;overflow-wrap:anywhere}
.bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:10px 0}
input,button{font:inherit;color:inherit;background:var(--ctl);border:1px solid var(--line);border-radius:4px;padding:4px 10px}
input{flex:1 1 180px;min-width:0;max-width:340px}
button{cursor:pointer}
#flame{position:relative;width:100%;overflow:hidden;border:1px solid var(--line);border-radius:4px;min-height:40px}
.f{position:absolute;height:17px;line-height:17px;font-size:12px;padding:0 3px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;color:#111111;cursor:pointer;border-right:1px solid var(--bg);border-radius:2px}
.f.anc{opacity:.55}
.f.hit{box-shadow:inset 0 0 0 2px #6a1bd1}
#detail,#matched{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;min-height:1.5em;overflow-wrap:anywhere}
#detail{margin:6px 0}
.tw{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
td,th{overflow-wrap:anywhere;white-space:nowrap;text-align:right;padding:3px 8px;border-bottom:1px solid var(--line);vertical-align:top}
td:last-child,th:last-child{text-align:left;white-space:normal;min-width:11em}
th{color:var(--mut);font-weight:600}
.up{color:#c5221f}.down{color:#1a66c8}
@media (prefers-color-scheme:dark){.up{color:#f28b82}.down{color:#8ab4f8}}
"""

_JS = r"""
(function () {
  "use strict";
  var D = JSON.parse(document.getElementById("data").textContent);
  var N = D.n, count = N.p.length, isDiff = D.kind === "diff";
  var ROW = 18, i;
  var flame = document.getElementById("flame");
  var detail = document.getElementById("detail");
  var matched = document.getElementById("matched");
  var search = document.getElementById("search");
  var kids = [], depth = [];
  for (i = 0; i < count; i++) { kids.push([]); depth.push(0); }
  // Nodes are stored parent-before-child, so one pass is enough.
  for (i = 1; i < count; i++) { kids[N.p[i]].push(i); depth[i] = depth[N.p[i]] + 1; }
  function label(id) { return D.labels[N.l[id]]; }
  for (i = 0; i < count; i++) {
    kids[i].sort(function (a, b) { var x = label(a), y = label(b); return x < y ? -1 : x > y ? 1 : 0; });
  }
  var basis = "a", zoom = 0, query = "", maxDelta = 0;
  if (isDiff) {
    for (i = 1; i < count; i++) { maxDelta = Math.max(maxDelta, Math.abs(N.v[i] - N.vb[i])); }
  }
  function val(id) { return basis === "a" ? N.v[id] : N.vb[id]; }
  function pct(x) { return (100 * x).toFixed(Math.abs(x) < 0.1 ? 2 : 1) + "%"; }
  function amount(x) { return D.unit === "s" ? x.toFixed(3) + " s" : Math.round(x) + " " + D.unit; }
  function describe(id) {
    if (isDiff) {
      var d = N.v[id] - N.vb[id];
      return label(id) + "  |  before " + pct(N.vb[id]) + ", after " + pct(N.v[id]) +
        ", change " + (d >= 0 ? "+" : "") + (100 * d).toFixed(2) + " points" +
        "  |  self: before " + pct(N.sb[id]) + ", after " + pct(N.s[id]);
    }
    return label(id) + "  |  total " + amount(N.v[id]) + " (" + pct(N.v[id] / D.total) +
      ")  |  self " + amount(N.s[id]) + " (" + pct(N.s[id] / D.total) + ")";
  }
  function hash(text) {
    var h = 0;
    for (var k = 0; k < text.length; k++) { h = (h * 31 + text.charCodeAt(k)) % 4096; }
    return h;
  }
  function color(id) {
    if (isDiff) {
      var d = N.v[id] - N.vb[id];
      var t = maxDelta > 0 ? Math.sqrt(Math.min(1, Math.abs(d) / maxDelta)) : 0;
      var from = [226, 228, 232], to = d >= 0 ? [224, 72, 60] : [66, 133, 222];
      return "rgb(" + from.map(function (c, k) { return Math.round(c + (to[k] - c) * t); }).join(",") + ")";
    }
    var h = hash(label(id));
    return "hsl(" + (8 + h % 44) + "," + (68 + h % 18) + "%," + (58 + (h >> 4) % 12) + "%)";
  }
  function hit(id) { return query !== "" && label(id).toLowerCase().indexOf(query) !== -1; }
  function box(id, x, w, row, ancestor, width) {
    var el = document.createElement("div");
    el.className = "f" + (ancestor ? " anc" : "") + (hit(id) ? " hit" : "");
    el.style.left = (100 * x) + "%";
    el.style.width = (100 * w) + "%";
    el.style.top = (row * ROW) + "px";
    el.style.backgroundColor = color(id);
    if (w * width > 28) { el.textContent = label(id); }
    el.title = describe(id);
    el.setAttribute("data-i", String(id));
    flame.appendChild(el);
  }
  function render() {
    while (flame.firstChild) { flame.removeChild(flame.firstChild); }
    var width = flame.clientWidth || 1000;
    var base = val(zoom), maxRow = 0, chain = [], a;
    if (!(base > 0)) { zoom = 0; base = val(0); }
    if (!(base > 0)) { flame.textContent = "Nothing to draw on this side."; return; }
    for (a = zoom; a !== 0; a = N.p[a]) { chain.push(a); }
    chain.push(0);
    chain.reverse();
    for (a = 0; a < chain.length - 1; a++) { box(chain[a], 0, 1, a, true, width); }
    var todo = [[zoom, 0, chain.length - 1]];
    while (todo.length) {
      var item = todo.pop(), id = item[0], x = item[1], row = item[2];
      var w = val(id) / base;
      if (w * width < 0.5) { continue; }
      box(id, x, w, row, false, width);
      if (row > maxRow) { maxRow = row; }
      var cx = x, ks = kids[id];
      for (var k = 0; k < ks.length; k++) {
        var cw = val(ks[k]) / base;
        if (cw > 0) { todo.push([ks[k], cx, row + 1]); cx += cw; }
      }
    }
    flame.style.height = ((maxRow + 1) * ROW + 2) + "px";
    if (query === "") { matched.textContent = ""; return; }
    // Share covered by matches, counting nested matches once.
    var under = [], sum = 0;
    for (i = 0; i < count; i++) {
      var inside = i > 0 && under[N.p[i]];
      var here = i > 0 && hit(i);
      if (here && !inside) { sum += val(i); }
      under.push(inside || here);
    }
    matched.textContent = "search matches " + pct(sum / (val(0) || 1)) + " of the profile";
  }
  function nodeOf(target) {
    var raw = target && target.getAttribute ? target.getAttribute("data-i") : null;
    return raw === null ? -1 : parseInt(raw, 10);
  }
  flame.addEventListener("click", function (ev) {
    var id = nodeOf(ev.target);
    if (id >= 0) { zoom = id; render(); }
  });
  flame.addEventListener("mouseover", function (ev) {
    var id = nodeOf(ev.target);
    if (id >= 0) { detail.textContent = describe(id); }
  });
  search.addEventListener("input", function () { query = search.value.toLowerCase(); render(); });
  document.getElementById("reset").addEventListener("click", function () {
    zoom = 0; search.value = ""; query = ""; render();
  });
  var swap = document.getElementById("swap");
  if (isDiff) {
    swap.addEventListener("click", function () {
      basis = basis === "a" ? "b" : "a";
      swap.textContent = "Widths: " + (basis === "a" ? "after" : "before") + " (click to switch)";
      render();
    });
  } else {
    swap.parentNode.removeChild(swap);
  }
  var resizeTimer = 0;
  window.addEventListener("resize", function () {
    window.clearTimeout(resizeTimer);
    resizeTimer = window.setTimeout(render, 100);
  });
  // The table: built cell by cell with textContent, never from HTML strings.
  var table = document.getElementById("table");
  var head = document.createElement("tr");
  D.columns.forEach(function (name) {
    var th = document.createElement("th");
    th.textContent = name;
    head.appendChild(th);
  });
  table.appendChild(head);
  D.rows.forEach(function (row) {
    var tr = document.createElement("tr");
    row.forEach(function (cell, k) {
      var td = document.createElement("td");
      td.textContent = cell;
      if (isDiff && k === 2) { td.className = cell.charAt(0) === "+" ? "up" : "down"; }
      tr.appendChild(td);
    });
    table.appendChild(tr);
  });
  render();
})();
"""

_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{csp}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>{title}</title>
<style>{css}</style>
</head>
<body>
<h1>{title}</h1>
<p class="sub">{subtitle}</p>
{notes}
<div class="bar">
<input id="search" type="search" placeholder="Search function or file" aria-label="Search function or file" autocomplete="off" spellcheck="false">
<button id="reset" type="button">Reset</button>
<button id="swap" type="button">Widths: after (click to switch)</button>
<span id="matched"></span>
</div>
<div id="flame" role="img" aria-label="{aria}"></div>
<div id="detail">{hint}</div>
<h2>{table_title}</h2>
<div class="tw"><table id="table"></table></div>
<noscript><p class="note">This report needs JavaScript to draw the graph. Nothing is loaded from the network.</p></noscript>
<script type="application/json" id="data">{data}</script>
<script>{js}</script>
</body>
</html>
"""


def _hash(text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return "'sha256-" + base64.b64encode(digest).decode("ascii") + "'"


def content_security_policy() -> str:
    return (
        f"default-src 'none'; script-src {_hash(_JS)}; style-src {_hash(_CSS)}; "
        "base-uri 'none'; form-action 'none'"
    )


def json_for_html(payload: Any) -> str:
    """JSON that is safe inside a ``<script>`` data block.

    ``ensure_ascii`` turns every non-ASCII character (including the line
    separators U+2028/2029 and lone surrogates) into a ``\\uXXXX`` escape; the
    three replacements stop the text from ever containing ``</script`` or
    ``<!--``.
    """
    text = json.dumps(payload, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def flatten_tree(root: Node, min_fraction: float, diff: bool) -> tuple[dict[str, list], list[str]]:
    """Turn the tree into parallel arrays, parents before children.

    A flat layout means neither Python's JSON encoder nor the browser has to
    recurse through a stack that may be thousands of frames deep. Subtrees
    below ``min_fraction`` of the total (on both sides, for a diff) are left
    out; their weight still counts in their parents' totals, so they show as
    a small gap rather than being re-attributed.
    """
    # Pass 1: list nodes depth-first and compute inclusive values bottom-up.
    order: list[tuple[Node, int]] = []
    todo: list[tuple[Node, int]] = [(root, -1)]
    while todo:
        node, parent = todo.pop()
        me = len(order)
        order.append((node, parent))
        todo.extend((child, me) for child in node.children.values())
    inclusive = [n.self_value for n, _ in order]
    inclusive_other = [n.other_value for n, _ in order]
    for i in range(len(order) - 1, 0, -1):
        parent = order[i][1]
        inclusive[parent] += inclusive[i]
        inclusive_other[parent] += inclusive_other[i]
    total = inclusive[0] or 1.0
    total_other = inclusive_other[0] or 1.0

    # Pass 2: keep the nodes that are big enough, renumbering as we go.
    labels: list[str] = []
    label_index: dict[str, int] = {}
    arrays: dict[str, list] = {"p": [], "l": [], "v": [], "s": []}
    if diff:
        arrays["vb"], arrays["sb"] = [], []
    new_index: dict[int, int] = {}
    for i, (node, parent) in enumerate(order):
        if parent != -1:
            if parent not in new_index:
                continue  # an ancestor was pruned
            big = inclusive[i] / total >= min_fraction
            if diff:
                big = big or inclusive_other[i] / total_other >= min_fraction
            if not big:
                continue
        new_index[i] = len(arrays["p"])
        idx = label_index.get(node.label)
        if idx is None:
            idx = label_index[node.label] = len(labels)
            labels.append(node.label)
        arrays["p"].append(new_index[parent] if parent != -1 else 0)
        arrays["l"].append(idx)
        arrays["v"].append(round(inclusive[i], 6))
        arrays["s"].append(round(node.self_value, 6))
        if diff:
            arrays["vb"].append(round(inclusive_other[i], 6))
            arrays["sb"].append(round(node.other_value, 6))
    return arrays, labels


def _render(payload: dict[str, Any], title: str, subtitle: str, notes: list[str], hint: str) -> str:
    notes_html = "\n".join(f'<p class="note">{html.escape(note)}</p>' for note in notes)
    return _PAGE.format(
        csp=html.escape(content_security_policy(), quote=True),
        title=html.escape(title),
        subtitle=html.escape(subtitle),
        notes=notes_html,
        aria=html.escape(f"{title}: flame graph, the same data is in the table below", quote=True),
        hint=html.escape(hint),
        table_title=html.escape(payload["table_title"]),
        css=_CSS,
        data=json_for_html(payload),
        js=_JS,
    )


def flame_html(
    profile: Profile,
    title: str = "sampleprof flame graph",
    weight: str = "time",
    by_thread: bool = False,
    min_percent: float = 0.01,
) -> str:
    """A self-contained interactive flame graph page for one profile."""
    counts = weight == "samples" or bool(profile.meta.get("weights_are_counts"))
    tree = build_tree(profile, weight, by_thread)
    arrays, labels = flatten_tree(tree, min_percent / 100.0, diff=False)
    unit = "samples" if counts else "s"
    rows = []
    for row in top_rows(profile, weight, "self", TABLE_ROWS):
        fmt = "{:.0f}" if counts else "{:.3f}"
        rows.append(
            [
                f"{row['self_percent']:.1f}%",
                fmt.format(row["self"]),
                f"{row['total_percent']:.1f}%",
                fmt.format(row["total"]),
                row["label"],
            ]
        )
    payload = {
        "kind": "flame",
        "unit": unit,
        "total": arrays["v"][0],
        "labels": labels,
        "n": arrays,
        "table_title": f"Top functions by self time (first {TABLE_ROWS})",
        "columns": ["self %", f"self {unit}", "total %", f"total {unit}", "function"],
        "rows": rows,
    }
    hint = "Width = share of time. Callers are above, callees below. Click a box to zoom in."
    return _render(payload, title, describe(profile), [], hint)


def diff_html(
    before: Profile,
    after: Profile,
    result: DiffResult,
    title: str = "sampleprof differential flame graph",
    by_thread: bool = False,
    min_percent: float = 0.01,
) -> str:
    """A differential flame graph: red grew, blue shrank, grey did not move."""
    tree = diff_tree(before, after, by_thread)
    arrays, labels = flatten_tree(tree, min_percent / 100.0, diff=True)
    rows = []
    for row in diff_rows(result, TABLE_ROWS):
        if row["q_value"] is None:
            verdict, q_text = "untested", "-"
        else:
            q_text = f"{row['q_value']:.2g}"
            if not row["significant"]:
                verdict = "noise"
            else:
                verdict = "SLOWER" if row["delta_points"] > 0 else "faster"
        rows.append(
            [
                f"{row['before_percent']:.2f}%",
                f"{row['after_percent']:.2f}%",
                f"{row['delta_points']:+.2f}",
                q_text,
                verdict,
                row["label"],
            ]
        )
    payload = {
        "kind": "diff",
        "unit": "share",
        "total": 1.0,
        "labels": labels,
        "n": arrays,
        "table_title": f"Biggest changes in {result.metric}-time share",
        "columns": ["before", "after", "change (points)", "q-value", "verdict", "function"],
        "rows": rows,
    }
    subtitle = f"before: {describe(before)}  |  after: {describe(after)}"
    hint = (
        "Red = bigger share of time than before, blue = smaller. Width = share in the "
        "'after' profile (switch with the button). Click a box to zoom in."
    )
    return _render(payload, title, subtitle, list(result.notes), hint)
