"""Write the report: one self-contained HTML page plus JSON and CSV tables.

Every table in the page is also a CSV, every rate links back to run ids, and every run row links to
its raw log and the line numbers the detection came from.
"""
from __future__ import annotations

import csv
import html
import json
import math
import os
import re
from typing import List, Optional

from . import __version__
from .analysis import LABEL, summarize, retain, load_attempts
from .score import MISS_CLASSES
from .runner import scrub_home
from .verify import verify

# Reference categorical palette (dataviz skill), light / dark, fixed order.
SERIES_LIGHT = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
SERIES_DARK = ["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#0ca30c", "#9085e9", "#e66767"]
MISS_LABELS = {"selected": "picked the right one", "other_skill": "picked another skill", "other_tool": "picked another MCP tool",
               "turn_limit_no_component": "ran out of turns first", "builtin_only": "used only built-in tools",
               "no_tool_call": "answered without any tool"}
KIND_LABELS = {"all": "All requests", "skill": "Skills", "tool": "MCP tools"}
ADAPTER_LABELS = {"claude-code": "Claude Code", "codex": "Codex CLI", "custom": "custom agent", "mock": "mock agent (not a model)"}
E = html.escape


def pc(x) -> str:
    return "n/a" if x is None or x != x else "%.1f%%" % (100 * x)


def pp(x) -> str:
    return "n/a" if x is None or x != x else "%+.1f\u00a0pp" % (100 * x)


def ci_pp(lo, hi) -> str:
    """'−18 to −4' in points, or 'not estimable' when there is no interval."""
    if lo is None or hi is None or lo != lo or hi != hi:
        return "not estimable"
    return "%s to %s" % (_pts(lo), _pts(hi))


def anchor(tid: str) -> str:
    return "t-" + re.sub(r"[^A-Za-z0-9_-]", "-", tid)


def nw(text: str) -> str:
    return '<span class="nw">%s</span>' % text


def short_method(m: str) -> str:
    m = m or ""
    return "Wilson" if m.startswith("Wilson") else ("bootstrap" if "bootstrap" in m else ("none" if m.startswith("none") else m))


def cond_label(c: str, sizes: dict) -> str:
    n = sizes.get(c)
    if c == "alone":
        return "alone"
    if c == "full":
        return "full (%s)" % ("{:,}".format(n) if n is not None else "all")
    if c.startswith("n"):
        return "{:,}".format(int(c[1:]))
    return c


# --------------------------------------------------------------------------- CSV / JSON
def write_csv(path: str, rows: List[dict]) -> None:
    if not rows:
        return
    keys = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        for r in rows:
            w.writerow({k: (round(v, 6) if isinstance(v, float) else (json.dumps(v) if isinstance(v, (list, dict)) else v))
                        for k, v in r.items()})


# --------------------------------------------------------------------------- SVG charts
def rate_chart(rates: List[dict], conds: List[str], sizes: dict, configs: List[str]) -> str:
    rows = [r for r in rates if r["requests"] == "all"]
    if not rows:
        return ""
    W, H, L, R, T, Bm = 720, 320, 56, 160, 16, 44
    pw, ph = W - L - R, H - T - Bm
    xs = {c: L + (pw * (i + 0.5) / len(conds)) for i, c in enumerate(conds)}
    y = lambda v: T + ph * (1 - v)
    out = ['<svg class="chart" viewBox="0 0 %d %d" role="img" aria-label="Selection rate by condition">' % (W, H)]
    for g in (0, .25, .5, .75, 1):
        out.append('<line class="grid" x1="%d" x2="%d" y1="%.1f" y2="%.1f"/>' % (L, L + pw, y(g), y(g)))
        out.append('<text class="axis" x="%d" y="%.1f" text-anchor="end" dy="4">%d%%</text>' % (L - 8, y(g), g * 100))
    for c in conds:
        out.append('<text class="axis" x="%.1f" y="%d" text-anchor="middle">%s</text>' % (xs[c], H - Bm + 20, E(cond_label(c, sizes))))
    out.append('<text class="axis" x="%.1f" y="%d" text-anchor="middle">installed components</text>' % (L + pw / 2, H - 6))
    for i, cfg in enumerate(configs):
        pts = [(xs[r["condition"]], r) for r in rows if r["config"] == cfg]
        if not pts:
            continue
        cls = "s%d" % (i % 8)
        out.append('<polyline class="ln %s" points="%s"/>' % (cls, " ".join("%.1f,%.1f" % (x, y(r["rate"])) for x, r in pts)))
        for x, r in pts:
            tip = "%s · %s: %s (%d/%d), 95%% %s–%s [%s]" % (cfg, cond_label(r["condition"], sizes), pc(r["rate"]), r["k"], r["n"],
                                                       pc(r["ci_lo"]), pc(r["ci_hi"]), r["ci_method"])
            out.append('<g class="hit" tabindex="0" data-tip="%s"><line class="ci %s" x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f"/>'
                       '<circle class="dot %s" cx="%.1f" cy="%.1f" r="5"/><rect x="%.1f" y="%d" width="24" height="%d" fill="transparent"/></g>'
                       % (E(tip), cls, x, x, y(r["ci_lo"]), y(r["ci_hi"]), cls, x, y(r["rate"]), x - 12, T, ph))
        lx, ly = pts[-1][0], y(pts[-1][1]["rate"])
        out.append('<text class="lbl" x="%.1f" y="%.1f" dy="4">%s</text>' % (L + pw + 10, ly + 0, E(_short(cfg))))
        out.append('<line class="ln %s" x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f" stroke-dasharray="2 3"/>' % (cls, lx + 8, L + pw + 6, ly, ly))
    out.append("</svg>")
    return "\n".join(out)


def miss_chart(misses: List[dict], sizes: dict, multi: bool = False) -> str:
    if not misses:
        return ""
    keys = ["selected"] + MISS_CLASSES
    bh, gap, L, W = 22, 10, 190, 720
    H = 30 + len(misses) * (bh + gap)
    pw = W - L - 20
    out = ['<svg class="chart" viewBox="0 0 %d %d" role="img" aria-label="Outcome of each run">' % (W, H)]
    for i, m in enumerate(misses):
        yy = 8 + i * (bh + gap)
        lab = ("%s · " % _short(m["config"]) if multi else "") + _cond_words(m["condition"], sizes)
        out.append('<text class="lbl" x="%d" y="%d" text-anchor="end" dy="13">%s</text>' % (L - 10, yy, E(lab)))
        x = L
        for j, k in enumerate(keys):
            v = m.get(k, 0)
            if not v:
                continue
            w = pw * v / m["n"]
            tip = "%s · %s: %s %d of %d (%s)" % (m["config"], cond_label(m["condition"], sizes), MISS_LABELS[k], v, m["n"], pc(v / m["n"]))
            out.append('<rect class="seg f%d" tabindex="0" data-tip="%s" x="%.1f" y="%d" width="%.1f" height="%d" rx="2"/>' % (j, E(tip), x, yy, max(0.5, w - 2), bh))
            x += w
    out.append("</svg>")
    legend = "".join('<span class="key"><i class="sw f%d"></i>%s</span>' % (j, E(MISS_LABELS[k])) for j, k in enumerate(keys))
    return '<div class="legend">%s</div>%s' % (legend, "\n".join(out))


def _short(cfg: str) -> str:
    return cfg if len(cfg) <= 22 else cfg[:21] + "…"


# --------------------------------------------------------------------------- HTML
def table(headers: List[str], rows: List[List[str]], cls: str = "") -> str:
    h = "".join("<th>%s</th>" % E(x) for x in headers)
    b = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % c for c in r) for r in rows)
    return '<div class="tw"><table class="%s"><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (cls, h, b)


CSS = """
:root{--surface:#fcfcfb;--bg:#f6f5f2;--ink:#0b0b0b;--ink2:#52514e;--muted:#8a8984;--rule:#e4e2dc;--grid:#ecebe6;--band:#fff7e0;
--s0:#2a78d6;--s1:#eb6834;--s2:#1baf7a;--s3:#eda100;--s4:#e87ba4;--s5:#008300;--s6:#6250d6;--s7:#e34948;}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--surface:#1a1a19;--bg:#121211;--ink:#f0efec;--ink2:#c3c2b7;
--muted:#8f8e88;--rule:#33332f;--grid:#2a2a27;--band:#2b2615;--s0:#3987e5;--s1:#d95926;--s2:#199e70;--s3:#c98500;--s4:#d55181;--s5:#0ca30c;--s6:#9085e9;--s7:#e66767;}}
:root[data-theme="dark"]{--surface:#1a1a19;--bg:#121211;--ink:#f0efec;--ink2:#c3c2b7;--muted:#8f8e88;--rule:#33332f;--grid:#2a2a27;--band:#2b2615;
--s0:#3987e5;--s1:#d95926;--s2:#199e70;--s3:#c98500;--s4:#d55181;--s5:#0ca30c;--s6:#9085e9;--s7:#e66767;}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,Roboto,sans-serif}
main{max-width:960px;margin:0 auto;padding:28px 16px 64px}h1{font-size:26px;margin:0 0 4px}h2{font-size:19px;margin:36px 0 8px;padding-top:8px;border-top:1px solid var(--rule)}
h3{font-size:15px;margin:18px 0 6px}p,li{color:var(--ink2)}.label{background:var(--band);border:1px solid var(--rule);border-radius:8px;padding:10px 14px;margin:14px 0;color:var(--ink)}
.card{background:var(--surface);border:1px solid var(--rule);border-radius:10px;padding:14px 16px;margin:12px 0}
.tw{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}th,td{text-align:left;padding:5px 8px;border-bottom:1px solid var(--rule);vertical-align:top}
th{color:var(--ink2);font-weight:600;white-space:nowrap}td code,li code,p code{font-size:12px}code{background:var(--grid);padding:1px 4px;border-radius:4px;word-break:break-all}
.chart{width:100%;height:auto;display:block}.grid{stroke:var(--grid);stroke-width:1}.axis{fill:var(--muted);font-size:11px}.lbl{fill:var(--ink2);font-size:12px}
.ln{fill:none;stroke-width:2}.ci{stroke-width:2;opacity:.55}.dot{stroke:var(--surface);stroke-width:2}
.s0{stroke:var(--s0)}.s1{stroke:var(--s1)}.s2{stroke:var(--s2)}.s3{stroke:var(--s3)}.s4{stroke:var(--s4)}.s5{stroke:var(--s5)}.s6{stroke:var(--s6)}.s7{stroke:var(--s7)}
circle.s0{fill:var(--s0)}circle.s1{fill:var(--s1)}circle.s2{fill:var(--s2)}circle.s3{fill:var(--s3)}circle.s4{fill:var(--s4)}circle.s5{fill:var(--s5)}circle.s6{fill:var(--s6)}circle.s7{fill:var(--s7)}
.f0{fill:var(--s0);background:var(--s0)}.f1{fill:var(--s1);background:var(--s1)}.f2{fill:var(--s2);background:var(--s2)}.f3{fill:var(--s3);background:var(--s3)}.f4{fill:var(--s4);background:var(--s4)}.f5{fill:var(--s5);background:var(--s5)}
.legend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:12px;color:var(--ink2);margin:4px 0 8px}.key{display:inline-flex;align-items:center;gap:6px}.sw{width:12px;height:12px;border-radius:3px;display:inline-block}
.seriesKey{display:inline-block;width:14px;height:3px;border-radius:2px;vertical-align:middle;margin-right:6px}
#tip{position:fixed;pointer-events:none;background:var(--surface);color:var(--ink);border:1px solid var(--rule);border-radius:6px;padding:6px 9px;font-size:12px;max-width:340px;box-shadow:0 2px 10px rgba(0,0,0,.15);display:none;z-index:9}
details{margin:10px 0}summary{cursor:pointer;color:var(--ink2)}.small{font-size:12px;color:var(--muted)}.nw{white-space:nowrap}.ok{color:var(--s5)}.warn{color:var(--s7)}
header{margin-bottom:6px}.brand{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);margin:0 0 6px}
h1{font-size:28px;letter-spacing:-.01em;line-height:1.2;text-wrap:balance}.sub{color:var(--ink2);margin:6px 0 0}
h2{border-top:none;margin:34px 0 10px;padding-top:0}
.answer{background:var(--surface);border:1px solid var(--rule);border-radius:12px;padding:18px 20px;margin:18px 0 10px}
.answer p{margin:10px 0 0;color:var(--ink)}.answer .cfg{margin:0 0 8px;font-weight:600}
.nums{display:flex;align-items:flex-end;gap:22px;flex-wrap:wrap}.nums>div{display:flex;flex-direction:column}
.big{font-size:44px;font-weight:700;line-height:1;font-variant-numeric:tabular-nums;letter-spacing:-.02em}.cap{font-size:13px;color:var(--ink2);margin-top:4px}
.arrow{font-size:28px;color:var(--muted);padding-bottom:18px}
.note{font-size:13px;color:var(--ink2);margin:8px 0 0}.trust{font-size:13px;margin:22px 0 0}
.checks li{margin:4px 0}.checks code,table.main code{word-break:normal;white-space:nowrap}table.main{font-size:14px}table.main td{padding:7px 10px 7px 0}.tag{font-size:11px;color:var(--muted)}
details{border-top:1px solid var(--rule);margin:0;padding:10px 0}details:last-of-type{border-bottom:1px solid var(--rule)}
summary{cursor:pointer;color:var(--ink);font-weight:600;font-size:14px}.fold{padding-top:10px}
.dumb{stroke:var(--muted);stroke-width:2}.dot-alone{fill:var(--surface);stroke:var(--s0);stroke-width:2.5}.dot-full{fill:var(--s0);stroke:var(--surface);stroke-width:2}
.val{fill:var(--ink);font-size:13px;font-weight:600;font-variant-numeric:tabular-nums}.lbl.strong{fill:var(--ink);font-weight:600;font-size:13px}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px}.zero{stroke:var(--muted);stroke-width:1.5}
.whisk{stroke:var(--s0);stroke-width:2.5;stroke-linecap:round;opacity:.45}.fdot{fill:var(--s0);stroke:var(--surface);stroke-width:2}
.fdot.same{fill:var(--muted)}.fdot.up{fill:var(--surface);stroke:var(--s0);stroke-width:2.5}.pts{font-weight:600;fill:var(--ink)}.row:hover>rect{fill:var(--grid)}
.card.scroll{overflow-x:auto}a{color:var(--s0)}a code{color:inherit}[tabindex]:focus{outline:2px solid var(--s0);outline-offset:2px}
.status{font-size:13px;border:1px solid var(--rule);border-radius:8px;padding:8px 12px;margin:14px 0 0;background:var(--surface);color:var(--ink2)}
.status b{color:var(--ink)}.status.bad{border-color:var(--s7)}.status.bad b.st{color:var(--s7)}.status b.st.okc{color:var(--s5)}
ol.find{padding-left:20px}ol.find li{margin:8px 0;color:var(--ink)}ol.find .small{display:block}.chg{font-size:15px;color:var(--ink2);margin:8px 0 0}.chart.wide{min-width:560px}
.tcard{background:var(--surface);border:1px solid var(--rule);border-radius:10px;padding:12px 16px;margin:12px 0}
.thead{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 14px}.thead code{font-size:14px;font-weight:600;background:none;padding:0}.thead .frac{color:var(--ink2);font-size:14px;font-variant-numeric:tabular-nums}
.desc{font-size:13px;color:var(--ink2);margin:6px 0 10px}.try{font-size:13px;color:var(--ink);margin:10px 0 2px}table.reqs{font-size:13px}table.reqs td{padding:6px 10px 6px 0}table.reqs th.c,table.reqs td.c{text-align:center;white-space:nowrap;padding-right:14px}
.yes{color:var(--s5);font-weight:700}.no{color:var(--s7);font-weight:700}table.reqs a{color:var(--muted);font-size:12px}
@media (max-width:600px){h1{font-size:22px}.big{font-size:34px}table{font-size:12px}}
"""

JS = """
const tip=document.getElementById('tip');
function show(el,x,y){tip.textContent=el.getAttribute('data-tip');tip.style.display='block';
 tip.style.left=Math.max(8,Math.min(x+14,window.innerWidth-tip.offsetWidth-8))+'px';tip.style.top=(y+14)+'px';}
document.querySelectorAll('[data-tip]').forEach(el=>{
 el.addEventListener('mousemove',e=>show(el,e.clientX,e.clientY));
 el.addEventListener('mouseleave',()=>{tip.style.display='none';});
 el.addEventListener('focus',()=>{const b=el.getBoundingClientRect();show(el,b.left,b.top+b.height/2);});
 el.addEventListener('blur',()=>{tip.style.display='none';});
 el.addEventListener('touchstart',e=>{const t=e.touches[0];show(el,t.clientX,t.clientY);},{passive:true});
});
"""


def _strip(cid: str) -> str:
    return cid.split(":", 1)[1] if cid and ":" in cid else (cid or "")


def _agent_text(cfg: str, plan: dict) -> str:
    d = (plan.get("configs") or {}).get(cfg) or {}
    name = ADAPTER_LABELS.get(d.get("adapter"), d.get("adapter") or cfg)
    ver = str(d.get("harness_version") or "").split(" ")[0]
    model = d.get("model_requested") or "default model"
    win = str(d.get("observation_window") or "")
    turns = win.split()[-1] if win.startswith("--max-turns") else None
    bits = ["%s %s" % (name, ver) if ver and ver not in ("None", "import") else name]
    if d.get("adapter") != "mock":
        bits.append(str(model))
    if turns:
        bits.append("up to %s turns" % turns)
    return " · ".join(bits)


def dumbbell_chart(rows: List[dict], a: str, b: str, sizes: dict) -> str:
    """One row per request group: hollow dot = alone, filled dot = the larger set, joined by a line."""
    W, L, R, T, rh = 720, 130, 70, 34, 52
    H = T + rh * len(rows) + 26
    pw = W - L - R
    x = lambda v: L + pw * v
    out = ['<svg class="chart" viewBox="0 0 %d %d" role="img" aria-label="Selection rate alone and with everything installed">' % (W, H)]
    for g in (0, .25, .5, .75, 1):
        out.append('<line class="grid" x1="%.1f" x2="%.1f" y1="%d" y2="%d"/>' % (x(g), x(g), T - 8, H - 26))
        out.append('<text class="axis" x="%.1f" y="%d" text-anchor="middle">%d%%</text>' % (x(g), H - 8, g * 100))
    out.append('<g class="legend-svg"><circle class="dot-alone" cx="%d" cy="12" r="6"/><text class="lbl" x="%d" y="16">alone</text>'
               '<circle class="dot-full" cx="%d" cy="12" r="6"/><text class="lbl" x="%d" y="16">with %s installed</text></g>'
               % (L, L + 12, L + 80, L + 92, E(_n_label(b, sizes))))
    for i, (label, ra, rb) in enumerate(rows):
        yy = T + rh * i + rh / 2
        out.append('<text class="lbl strong" x="%d" y="%.1f" text-anchor="end" dy="4">%s</text>' % (L - 14, yy, E(label)))
        out.append('<line class="dumb" x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f"/>' % (x(ra["rate"]), x(rb["rate"]), yy, yy))
        for r, cls, cond in ((ra, "dot-alone", a), (rb, "dot-full", b)):
            tip = "%s, %s: %s (%d requests, %d runs), 95%% interval %s to %s" % (label, _cond_words(cond, sizes), pc(r["rate"]), r.get("n_requests", 0), r["n"], pc(r["ci_lo"]), pc(r["ci_hi"]))
            out.append('<g class="hit" tabindex="0" data-tip="%s"><circle class="%s" cx="%.1f" cy="%.1f" r="7"/><rect x="%.1f" y="%.1f" width="24" height="24" fill="transparent"/></g>'
                       % (E(tip), cls, x(r["rate"]), yy, x(r["rate"]) - 12, yy - 12))
        lo, hi = sorted([ra["rate"], rb["rate"]])
        out.append('<text class="val" x="%.1f" y="%.1f" dy="4">%s</text>' % (x(hi) + 12, yy, pc0(hi)))
        if pc0(lo) != pc0(hi):
            if x(lo) - L < 48 or x(hi) - x(lo) < 10:  # no room on the left: put it under the dot
                out.append('<text class="val" x="%.1f" y="%.1f" text-anchor="middle">%s</text>' % (x(lo), yy + 24, pc0(lo)))
            else:
                out.append('<text class="val" x="%.1f" y="%.1f" text-anchor="end" dy="4">%s</text>' % (x(lo) - 12, yy, pc0(lo)))
    out.append("</svg>")
    return "\n".join(out)


def _pts(v: float) -> str:
    """Change in percentage points with a real minus sign: −67, 0, +33."""
    n = round(100 * v)
    return "0" if n == 0 else ("+%d" % n if n > 0 else "−%d" % -n)


def change_forest(rows: List[dict], largest: str, sizes: dict, shown: Optional[dict] = None, linked: Optional[set] = None) -> str:
    """Forest plot: one row per skill or tool, the change alone -> largest on its own requests, 95% interval whisker.
    Skills and MCP tools in separate groups, each sorted by the drop (largest first)."""
    W, R, rh = 720, 130, 24
    L = min(300, max(150, int(7.3 * max(len(_strip(r["target"])) for r in rows)) + 32))  # room for the longest name (12px mono)
    los = [r["change_lo"] if r.get("change_lo") is not None else r["change"] for r in rows]
    his = [r["change_hi"] if r.get("change_hi") is not None else r["change"] for r in rows]
    lo = min(-0.25, min(los))
    hi = max(0.0, max(his))
    lo, hi = math.floor(lo * 4 + 1e-9) / 4, math.ceil(hi * 4 - 1e-9) / 4
    x0, x1 = L + 8, W - R - 8
    x = lambda v: x0 + (x1 - x0) * (v - lo) / (hi - lo)
    groups = []
    for kind, title in (("skill", "Skills"), ("tool", "MCP tools")):
        g = [r for r in rows if r["target"].startswith(kind + ":")]
        if g:
            g.sort(key=lambda r: (r["change"], -_frac_rate(r.get("alone")), r["target"]))
            groups.append((title, g))
    body, y = [], 34
    for title, g in groups:
        body.append('<text class="lbl strong" x="%d" y="%d">%s</text>' % (12, y + 4, E(title)))
        y += 22
        for r in g:
            name = _strip(r["target"])
            a, b_ = r.get("alone", "?"), r.get(largest, "?")
            tip = "%s: alone %s, with %s installed %s. Change %s points (95%% interval %s), %d request%s." % (
                name, _of(a), _n_label(largest, sizes), _of(b_), _pts(r["change"]), ci_pp(r.get("change_lo"), r.get("change_hi")),
                r["change_pairs"], "" if r["change_pairs"] == 1 else "s")
            li = (shown or {}).get((r["config"], largest, r["target"]))
            if li:
                tip += " Shown to the agent: %s." % li["status"]
            cut = bool(li and li["status"] != "described")
            cls = "fdot" if r["change"] < 0 else ("fdot up" if r["change"] > 0 else "fdot same")
            link = r["target"] in (linked or set())
            if link:
                body.append('<a href="#%s">' % anchor(r["target"]))
            body.append('<g class="hit row" tabindex="0" data-tip="%s"><rect x="0" y="%.1f" width="%d" height="%d" rx="4" fill="transparent"/>' % (E(tip), y - rh / 2, W, rh))
            body.append('<text class="lbl mono" x="%d" y="%.1f" text-anchor="end" dy="4">%s%s</text>' % (L - 10, y, E(name), " *" if cut else ""))
            if r.get("change_lo") is not None and r["change_hi"] > r["change_lo"]:
                body.append('<line class="whisk" x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f"/>' % (x(r["change_lo"]), x(r["change_hi"]), y, y))
            body.append('<circle class="%s" cx="%.1f" cy="%.1f" r="5.5"/>' % (cls, x(r["change"]), y))
            body.append('<text class="lbl" x="%d" y="%.1f" dy="4"><tspan class="pts">%s</tspan>  %s → %s</text></g>'
                        % (W - R + 8, y, _pts(r["change"]), E(str(a)), E(str(b_))))
            if link:
                body.append("</a>")
            y += rh
        y += 10
    top, bottom = 22, y - 8
    ticks = []
    v = lo
    while v <= hi + 1e-9:
        ticks.append('<line class="%s" x1="%.1f" x2="%.1f" y1="%d" y2="%d"/>' % ("zero" if abs(v) < 1e-9 else "grid", x(v), x(v), top, bottom))
        ticks.append('<text class="axis" x="%.1f" y="14" text-anchor="middle">%s</text>' % (x(v), _pts(v)))
        v += 0.25
    ticks.append('<text class="axis" x="%d" y="14">alone → %s</text>' % (W - R + 8, E(_n_label(largest, sizes))))
    H = y + 18
    cap = '<text class="axis" x="%.1f" y="%d" text-anchor="middle">change in percentage points, on the same requests</text>' % ((x0 + x1) / 2, y + 8)
    return ('<svg class="chart wide" viewBox="0 0 %d %d" role="img" aria-label="Change in how often each skill and tool was picked, alone versus with %s installed, sorted by the drop">'
            % (W, H, E(_n_label(largest, sizes))) + "".join(ticks) + "".join(body) + cap + "</svg>")


def _frac_rate(v) -> float:
    try:
        k, n = (int(x) for x in str(v).split("/"))
        return k / n if n else 0.0
    except ValueError:
        return 0.0


def _of(v) -> str:
    try:
        k, n = (int(x) for x in str(v).split("/"))
        return "%d of %d" % (k, n)
    except ValueError:
        return str(v)


def _excerpt(text: str, n: int = 260) -> str:
    text = " ".join((text or "").split())
    if len(text) <= n:
        return text
    cut = text[:n].rsplit(" ", 1)[0].rstrip(",.;:")
    return cut + "…"


def _run_what(r: dict, target: str, lookalike: set) -> str:
    """What one missed run did instead, in words (HTML)."""
    others = [x for x in r["components"] if x != target]
    if others:
        lk = " (look-alike)" if (target, others[0]) in lookalike else ""
        return "picked <code>%s</code>%s" % (E(_strip(others[0])), lk)
    if r["miss_class"] == "builtin_only" and r.get("builtins"):
        return "used built-in tools only (%s)" % E(", ".join(sorted(set(r["builtins"]))[:4]))
    if r["miss_class"] == "turn_limit_no_component" and r.get("builtins"):
        return "ran out of turns using %s" % E(", ".join(sorted(set(r["builtins"]))[:4]))
    return E(MISS_LABELS.get(r["miss_class"] or "", r["miss_class"] or "?"))


def request_card(t: dict, runs: List[dict], largest: str, sizes: dict, texts: dict, descs: dict, lookalike: set,
                 raw_prefix: str, multi: bool, listed: Optional[dict] = None) -> str:
    """One skill or tool: its description, then every request with a mark for alone and for the largest set
    (planned runs), extra runs in their own column, and a next step built from what the runs show."""
    tid, cfg = t["target"], t["config"]
    allr = [r for r in runs if r["config"] == cfg and r["target"] == tid and r["condition"] in ("alone", largest)]
    mine = [r for r in allr if not r.get("extra")]
    extra = [r for r in allr if r.get("extra")]
    req_ids = sorted({r["request_id"] for r in mine}, key=lambda q: (len(q), q))
    look = sorted({b for a, b in lookalike if a == tid})
    ka, na = sum(r["selected"] for r in mine if r["condition"] == "alone"), sum(1 for r in mine if r["condition"] == "alone")
    kb, nb = sum(r["selected"] for r in mine if r["condition"] == largest), sum(1 for r in mine if r["condition"] == largest)
    head = '<div class="thead"><code>%s</code><span class="frac">picked alone in %d of %d → with %s in %d of %d runs</span>%s%s</div>' % (
        E(_strip(tid)), ka, na, E(_n_label(largest, sizes)), kb, nb,
        ('<span class="tag">look-alike: %s</span>' % ", ".join("<code>%s</code>" % E(_strip(x)) for x in look)) if look else "",
        (' <span class="tag">%s</span>' % E(cfg)) if multi else "")
    d = descs.get(tid, "")
    desc = ('<p class="desc" title="%s">“%s”</p>' % (E(" ".join(d.split())), E(_excerpt(d)))) if d else ""
    alts = sorted({a for r in mine for a in (r.get("accept") or []) if a != tid})
    if alts:
        desc += '<p class="desc">Also accepted as right for these requests: %s.</p>' % ", ".join("<code>%s</code>" % E(_strip(a)) for a in alts)

    def mark(rs):
        if not rs:
            return "—"
        k = sum(1 for r in rs if r["selected"])
        alt = any(r["selected"] and not r.get("exact", True) for r in rs)
        star = '<span title="an accepted alternative was picked, not the named one">*</span>' if alt else ""
        if len(rs) == 1:
            return ('<span class="yes" title="picked">✓</span>' if k else '<span class="no" title="not picked">✗</span>') + star
        return "%d/%d%s" % (k, len(rs), star)

    rows = []
    for q in req_ids:
        ra = [r for r in mine if r["request_id"] == q and r["condition"] == "alone"]
        rb = [r for r in mine if r["request_id"] == q and r["condition"] == largest]
        xa = [r for r in extra if r["request_id"] == q and r["condition"] == "alone"]
        xb = [r for r in extra if r["request_id"] == q and r["condition"] == largest]
        what = []
        for label, rs in (("alone", ra + xa), (_n_label(largest, sizes), rb + xb)):
            for r in rs:
                if not r["selected"]:
                    log = (' <a href="%s/%s">log</a>' % (E(raw_prefix), E(r["raw_log"]))) if r.get("raw_log") else ""
                    what.append("%s%s%s%s" % (("%s: " % E(label)) if ra and rb else "", "extra run: " if r.get("extra") else "",
                                              _run_what(r, tid, lookalike), log))
        xcell = ("%d/%d → %d/%d" % (sum(r["selected"] for r in xa), len(xa), sum(r["selected"] for r in xb), len(xb))) if (xa or xb) else ""
        rows.append('<tr><td>%s</td><td class="c">%s</td><td class="c">%s</td>%s<td>%s</td></tr>' % (
            E(texts.get(q, q)), mark(ra), mark(rb), ('<td class="c">%s</td>' % xcell) if extra else "",
            "<br>".join(what) or '<span class="small">picked every time</span>'))
    tbl = ('<div class="tw"><table class="reqs"><tr><th>request</th><th class="c">alone</th><th class="c">%s</th>%s<th>when missed</th></tr>%s</table></div>'
           % (E(_n_label(largest, sizes)), '<th class="c" title="extra runs, alone → full; not counted in the rates">extra runs</th>' if extra else "", "".join(rows)))
    if listed:
        desc += '<p class="desc">Shown to the agent with %s installed: <b>%s</b>%s.</p>' % (
            E(_n_label(largest, sizes)), E(listed["status"]),
            (" (%d of %d characters)" % (listed["chars_shown"], listed["chars_installed"])) if listed["status"] == "description cut" else "")
    hint = '<div class="try">%s</div>' % what_to_try(tid, mine, largest, listed, lookalike, d, t.get("change"))
    return '<div class="tcard" id="%s">%s%s%s%s</div>' % (anchor(tid), head, desc, tbl, hint)


def what_to_try(tid: str, mine: List[dict], largest: str, listed: Optional[dict], lookalike: set, desc: str = "",
                change: Optional[float] = None) -> str:
    """What was seen, a possible reason, and the next test. The runs show what the agent did, not why,
    so this never states a cause as fact and never recommends removing a skill on one observation."""
    thing = "tool" if tid.startswith("tool:") else "skill"
    alone = [r for r in mine if r["condition"] == "alone"]
    full = [r for r in mine if r["condition"] == largest]
    ka, na = sum(r["selected"] for r in alone), len(alone)
    misses = [r for r in full if not r["selected"]]
    m = len(misses)
    others = {}
    for r in misses:
        for x in r["components"][:1]:
            if x != tid:
                others[x] = others.get(x, 0) + 1
    n_other = sum(others.values())
    n_builtin = sum(1 for r in misses if not r["components"] and r["miss_class"] == "builtin_only")
    n_turns = sum(1 for r in misses if r["miss_class"] == "turn_limit_no_component")
    n_none = sum(1 for r in misses if r["miss_class"] == "no_tool_call")
    rerun = "rerun the same frozen requests into a new folder and compare the two reports"
    fresh = "check the change on requests you did not tune it on"

    def out(seen, why, test):
        return "<p><b>Seen:</b> %s</p><p><b>Possible reason:</b> %s</p><p><b>Next test:</b> %s</p>" % (seen, why, test)

    if listed and listed["status"] in ("name only", "not listed", "description cut"):
        return out("With everything installed, the skill list the agent received had it as <i>%s</i>." % E(listed["status"]),
                   "A skill shown without its description can only be picked by its name. This is one cause the runs can confirm; there may be others.",
                   "Raise the listing budget (<code>--listing-budget</code>) or test with fewer skills installed, then %s." % rerun)
    parts = []
    if n_builtin:
        parts.append("%d used only built-in tools" % n_builtin)
    for x, n in sorted(others.items(), key=lambda kv: -kv[1]):
        parts.append("%d picked <code>%s</code>%s" % (n, E(_strip(x)), " (look-alike)" if (tid, x) in lookalike else ""))
    if n_turns:
        parts.append("%d ran out of turns" % n_turns)
    if n_none:
        parts.append("%d answered without a tool" % n_none)
    seen_full = ("Of the %d missed run%s with everything installed, %s." % (m, "" if m == 1 else "s", "; ".join(parts))) if m else ""
    if na and ka / na < 0.5:
        return out("Picked in %d of %d runs even when it was the only %s installed. %s" % (ka, na, thing, seen_full),
                   "The logs do not say why. Possibilities: the description does not match how these requests are worded; "
                   "the requests can reasonably be handled without it (the test folder is empty, so a request about a file finds no file)%s." % (
                       "; or the turn limit" if n_turns else ""),
                   "Read the requests and misses above and check that they really call for this %s. If they do, try one description change "
                   "(for example, say when to use it), %s, and %s." % (thing, rerun, fresh))
    if change is not None and change < 0 and m:
        if n_other > n_builtin + n_turns + n_none:
            top = max(others.items(), key=lambda kv: kv[1])[0]
            return out(seen_full,
                       "<code>%s</code> may cover these requests too. Whether that is a mistake depends on what you intend." % E(_strip(top)),
                       "If either is fine for these requests, add <code>%s</code> to their <code>accept</code> list and re-make the report. "
                       "If not, try making each description say when to use it rather than the other, then %s." % (E(_strip(top)), rerun))
        return out(seen_full,
                   "The logs do not say why. With more installed, the agent more often did the work with its own tools%s." % (
                       ", which in an empty test folder can mean searching for files that are not there" if any(
                           set(r.get("builtins") or []) & {"Glob", "Grep", "Read", "LS"} for r in misses) else ""),
                   "Check whether these requests need this %s. Then try one change, such as a description that says when to use it, "
                   "or fewer %ss installed, %s, and %s. If it must always run, call it by name." % (thing, thing, rerun, fresh))
    return out(seen_full or "No clear change on these requests.", "None suggested by these runs.", "Nothing to try from this run.")


def pc0(x) -> str:
    return "n/a" if x is None or x != x else "%d%%" % round(100 * x)


def _n_label(c: str, sizes: dict) -> str:
    n = sizes.get(c)
    if c == "full":
        return "all %s" % ("{:,}".format(n) if isinstance(n, int) else "")
    if c.startswith("n") and c[1:].isdigit():
        return "{:,}".format(int(c[1:]))
    return c


def _cond_words(c: str, sizes: dict) -> str:
    return "alone" if c == "alone" else "with %s installed" % _n_label(c, sizes)


def verified_ok(ver: dict, retained: int) -> bool:
    return bool(ver.get("checked")) and not ver["mismatches"] and not ver.get("raw_hash_mismatch") \
        and not ver.get("without_raw_log") and ver["checked"] == retained


def status_block(s: dict, ver: dict, sizes: dict) -> str:
    """One line above the result: is the comparison complete, how many requests it rests on, were the logs checked."""
    st = s.get("status") or {}
    retained = s["counts"]["retained"]
    state = st.get("state", "complete")
    bits = []
    if st.get("planned_runs") is not None:
        bits.append("%d of %d planned runs done" % (st["planned_done"], st["planned_runs"]))
    if st.get("missing_by_condition"):
        bits.append("missing: " + ", ".join("%d %s" % (n, _cond_words(c, sizes)) for c, n in sorted(st["missing_by_condition"].items())))
    if st.get("failed_jobs"):
        bits.append("%d failed every attempt" % st["failed_jobs"])
    pr = st.get("paired_requests") or {}
    if pr and len(st.get("conditions_compared") or []) > 1:
        n = min(pr.values())
        out_ = max((st.get("outside_cohort") or {}).values() or [0])
        bits.append("%d request%s in the comparison%s" % (n, "" if n == 1 else "s", (" (%d left out: not run in every setup)" % out_) if out_ else ""))
    if st.get("extra_runs"):
        bits.append("%d extra runs as a stability check" % st["extra_runs"])
    if ver.get("checked") or ver.get("without_raw_log"):
        bits.append("%d of %d kept runs re-checked against their raw logs%s%s" % (
            ver.get("matching", 0), retained,
            ("; %d mismatch" % len(ver["mismatches"])) if ver.get("mismatches") else "",
            ("; %d raw logs missing" % ver["without_raw_log"]) if ver.get("without_raw_log") else ""))
    good_v = verified_ok(ver, retained) or (not ver.get("checked") and not ver.get("without_raw_log"))
    word = {"complete": "Complete", "partial": "Partial run", "no comparison": "No comparison possible", "empty": "No runs"}.get(state, state)
    if state == "complete" and not good_v:
        word = "Complete, but not fully verified"
    bad = state != "complete" or not good_v
    tail = ""
    if state == "partial":
        tail = " Rates use only requests that ran in every setup. Re-run the same command to finish."
    elif state == "no comparison":
        tail = " No request ran in every setup, so nothing below compares the setups."
    if not good_v:
        tail += " See Details, Audit trail."
    return '<p class="status%s"><b class="st%s">%s.</b> %s.%s</p>' % (" bad" if bad else "", "" if bad else " okc", E(word), E(" · ".join(bits)), E(tail))


def render_html(s: dict, ver: dict, raw_prefix: str = "..") -> str:
    plan = s.get("plan") or {}
    sizes = plan.get("condition_sizes") or {}
    configs, conds = s["counts"]["configs"], s["counts"]["conditions"]
    runs = s["runs"]
    multi = len(configs) > 1
    largest = [c for c in conds if c != "none"][-1] if conds else None
    targets = sorted({r["target"] for r in runs if r.get("target") and r["kind"] in ("skill", "tool")})
    started = sorted(x.get("started") or "" for x in s.get("_raw_retained", []) if x.get("started"))
    lookalike = set()
    for pr in (s.get("audit") or {}).get("lookalikes", []):
        lookalike.add((pr["a"], pr["b"])); lookalike.add((pr["b"], pr["a"]))
    P = []

    # ---------------------------------------------------------------- header
    P.append("<header><p class=\"brand\">Fitting Room report</p>")
    req = plan.get("requests") or {}
    test_words = "tested alone and %s" % _cond_words(largest, sizes) if largest and largest != "alone" and "alone" in conds else \
        "tested with " + ", ".join(_n_label(c, sizes) for c in conds) + " installed"
    sub = ["%s requests for %d skills and tools" % (req.get("n", len({r['request_id'] for r in runs})), len(targets)), test_words]
    if not multi and configs:
        sub.append(_agent_text(configs[0], plan))
    if started:
        sub.append(started[0][:10])
    P.append("<h1>Does the agent pick the right skill or tool?</h1>")
    P.append('<p class="sub">%s</p></header>' % E(" · ".join(sub)))

    # ---------------------------------------------------------------- can this run be trusted
    P.append(status_block(s, ver, sizes))

    # ---------------------------------------------------------------- the answer
    st = s.get("status") or {}
    for cfg in configs:
        pr = next((p for p in s["paired"] if p["config"] == cfg and p.get("requests", "all") == "all"
                   and p["from_condition"] == "alone" and p["to_condition"] == largest), None)
        ra = next((r for r in s["rates"] if r["config"] == cfg and r["requests"] == "all" and r["condition"] == "alone"), None)
        rb = next((r for r in s["rates"] if r["config"] == cfg and r["requests"] == "all" and r["condition"] == largest), None)
        P.append('<section class="answer">')
        if multi:
            P.append('<p class="cfg">%s</p>' % E(_agent_text(cfg, plan)))
        if pr and ra and rb and largest != "alone":
            P.append('<div class="nums"><div><span class="big">%s</span><span class="cap">alone</span></div><div class="arrow">→</div>'
                     '<div><span class="big">%s</span><span class="cap">%s</span></div></div>' % (pc0(pr["rate_from"]), pc0(pr["rate_to"]), E(_cond_words(largest, sizes))))
            P.append('<p class="chg">Change: <b>%s points</b> (95%% interval %s), on the same %d requests.</p>'
                     % (_pts(pr["diff"]), ci_pp(pr["ci_lo"], pr["ci_hi"]), pr["n_pairs"]))
            if ra.get("equal_runs_per_request", True) and rb.get("equal_runs_per_request", True) and ra["n"] == ra["n_requests"]:
                txt = ("When the right skill or tool was the only one installed, the agent picked it in %d of %d runs. "
                       "%s, in %d of %d." % (ra["k"], ra["n"], _cond_words(largest, sizes).capitalize(), rb["k"], rb["n"]))
            else:
                txt = ("Across %d requests (%d runs each where all ran), the agent picked the right skill or tool for %s of them when it was "
                       "the only one installed, and for %s %s." % (pr["n_pairs"], int(plan.get("reps") or 1), pc0(pr["rate_from"]),
                                                                   pc0(pr["rate_to"]), _cond_words(largest, sizes)))
            txt += " Request by request, %d got worse and %d got better." % (pr["requests_worse"], pr["requests_better"])
            P.append("<p>%s</p>" % E(txt))
            alt = (ra.get("via_alternative") or 0) + (rb.get("via_alternative") or 0)
            if alt:
                P.append('<p class="note">%d of the runs counted as picked used an accepted alternative rather than the named skill or tool '
                         '(marked * in the request tables).</p>' % alt)
            stb = s.get("stability") or {}
            if stb.get("requests"):
                P.append('<p class="note"><b>Stability check:</b> the %d requests whose first result differed between the two setups got '
                         '%d extra runs (not counted above, because they were chosen by their result). The change held in %d, reversed in %d, '
                         'and did not show in the extra runs for %d.</p>' % (stb["requests"], stb["extra_runs"], stb["held"], stb["reversed"], stb["none"]))
        elif largest and largest != "alone" and "alone" in conds:
            P.append("<p><b>No comparison is available:</b> no request has a kept run in both setups. What was observed in each setup on its own:</p>")
            P.append("<ul>%s</ul>" % "".join("<li>%s: %d of %d runs picked the right one</li>" % (
                E(_cond_words(c, sizes)), sum(r["selected"] for r in runs if r["config"] == cfg and r["condition"] == c and not r.get("extra") and r["kind"] in ("skill", "tool")),
                sum(1 for r in runs if r["config"] == cfg and r["condition"] == c and not r.get("extra") and r["kind"] in ("skill", "tool"))) for c in conds if c != "none"))
        else:
            r0 = next((r for r in s["rates"] if r["config"] == cfg and r["requests"] == "all"), None)
            if r0:
                P.append('<div class="nums"><div><span class="big">%s</span><span class="cap">picked the right one</span></div></div>' % pc0(r0["rate"]))
        P.append("</section>")
    if s.get("explicit_only"):
        P.append('<p class="note"><b>Not tested:</b> %s %s set to run only when called by name, so the agent is not meant to pick %s on its own. '
                 'Their requests are left out of every rate.</p>' % (", ".join("<code>%s</code>" % E(_strip(x)) for x in s["explicit_only"]),
                                                                     "is" if len(s["explicit_only"]) == 1 else "are", "it" if len(s["explicit_only"]) == 1 else "them"))
    win = next((d.get("observation_window") for d in (plan.get("configs") or {}).values() if d.get("observation_window")), "")
    turns = win.split()[-1] if str(win).startswith("--max-turns") else None
    P.append('<p class="note"><b>What this measures:</b> whether the agent called the right skill or MCP tool%s. '
             'Not whether the answer was good: skills and tools were stand-ins, so nothing was actually done. '
             'Every run starts in an empty folder, so a request about “this file” has no file to find; '
             'compare the two columns with each other, not with your daily use.</p>'
             % (" within %s turns" % turns if turns else " before the run ended"))

    # ---------------------------------------------------------------- one chart
    two = [c for c in conds if c != "none"]
    if len(two) == 2 and two[0] == "alone":
        for cfg in configs:
            kinds = [k for k in ("all", "skill", "tool") if any(r["config"] == cfg and r["requests"] == k for r in s["rates"])]
            rows = []
            for k in kinds:
                ra = next((r for r in s["rates"] if r["config"] == cfg and r["requests"] == k and r["condition"] == "alone"), None)
                rb = next((r for r in s["rates"] if r["config"] == cfg and r["requests"] == k and r["condition"] == two[1]), None)
                if ra and rb:
                    rows.append((KIND_LABELS.get(k, k), ra, rb))
            if rows:
                P.append('<div class="card">%s</div>' % dumbbell_chart(rows, "alone", two[1], sizes))
    elif conds:
        if multi:
            P.append('<div class="legend">%s</div>' % "".join('<span class="key"><i class="seriesKey" style="background:var(--s%d)"></i>%s</span>' % (i % 8, E(c)) for i, c in enumerate(configs)))
        P.append('<div class="card">%s</div>' % rate_chart(s["rates"], conds, sizes, configs))

    # ---------------------------------------------------------------- what the agent was shown
    shown = {(r["config"], r["condition"], r["target"]): r for r in (s.get("listing") or [])}
    if largest:
        for cfg in configs:
            rows_l = [r for (c, cond, _), r in shown.items() if c == cfg and cond == largest]
            if rows_l:
                bad = sorted(_strip(r["target"]) for r in rows_l if r["status"] != "described")
                txt = ("<b>What the agent was shown:</b> %s, the skill list it received had %s entries, %s with a description. "
                       % (E(_cond_words(largest, sizes)).capitalize(), "{:,}".format(rows_l[0]["entries"]), "{:,}".format(rows_l[0]["entries_with_description"])))
                if bad:
                    txt += ("%d of the %d tested skills had no full description in it: %s. A skill listed by name only can only be picked for its name."
                            % (len(bad), len(rows_l), ", ".join("<code>%s</code>" % E(b) for b in bad[:12]) + (" and %d more" % (len(bad) - 12) if len(bad) > 12 else "")))
                else:
                    txt += "All %d tested skills were listed with their description, so a miss here is not a cut listing." % len(rows_l)
                P.append('<p class="note">%s%s</p>' % (("<span class=\"tag\">%s</span> " % E(cfg)) if multi else "", txt))

    # ---------------------------------------------------------------- which skills to look at
    worse, weak, held = [], [], []
    if "alone" in conds and largest and largest != "alone":
        for t in s["per_target"]:
            if "change" not in t:
                continue
            if t["change"] < 0:
                worse.append(t)
            if t.get("rate_alone", 1) < 0.5:
                weak.append(t)
            if t["change"] >= 0 and t.get("rate_alone", 1) >= 0.5:
                held.append(t)
        worse.sort(key=lambda t: (t["change"], t["target"]))
        weak.sort(key=lambda t: (t.get("rate_alone", 0), t["target"]))
    carded = []
    for t in worse + weak:
        if (t["config"], t["target"]) not in [(c["config"], c["target"]) for c in carded]:
            carded.append(t)
    linked = {t["target"] for t in carded}

    if carded:
        P.append("<h2>What to look at first</h2>")
        items = []
        every = lambda t: t.get("change_lo") is None and t.get("requests_worse") == t.get("change_pairs")
        sure = [t for t in worse if (t.get("change_hi") is not None and t["change_hi"] < 0) or every(t)]
        for t in (sure or worse)[:3]:
            if every(t):
                why = "all %d of its requests got worse, so no interval can be computed" % t["change_pairs"]
            else:
                why = "95%% interval %s%s" % (ci_pp(t.get("change_lo"), t.get("change_hi")), "" if t in sure else ", which includes no change")
            items.append('<a href="#%s"><code>%s</code></a> dropped %s points (%s → %s runs; %s).' % (
                anchor(t["target"]), E(_strip(t["target"])), _pts(-t["change"]).lstrip("+"), E(t.get("alone", "?")), E(t.get(largest, "?")), why))
        for t in weak[:2]:
            items.append('<a href="#%s"><code>%s</code></a> was picked in only %s runs even when installed alone: a weak start, separate from any drop.' % (
                anchor(t["target"]), E(_strip(t["target"])), E(_of(t.get("alone", "?")))))
        P.append('<ol class="find">%s</ol>' % "".join("<li>%s</li>" % x for x in items))
        P.append('<p class="small">Each links to its requests and a next test. Change one thing at a time, rerun the same frozen requests into a new folder, '
                 'and compare; check a change that helps on requests you did not tune it on.</p>')

    # ---------------------------------------------------------------- skill by skill (forest plot)
    if "alone" in conds and largest and largest != "alone":
        for cfg in configs:
            rows_f = [t for t in s["per_target"] if t["config"] == cfg and "change" in t]
            if len(rows_f) >= 2:
                P.append("<h2>Skill by skill%s</h2>" % (" · %s" % E(_agent_text(cfg, plan)) if multi else ""))
                per = sorted({t["change_pairs"] for t in rows_f})
                P.append('<p class="note">How much each one\'s pick rate changed between installed alone and %s, on the same requests. '
                         'Biggest drop first. The line is the 95%% interval%s. A row with no line has no interval (every request changed the same way). '
                         'Rows for the skills discussed below link to their requests.</p>'
                         % (E(_cond_words(largest, sizes)),
                            (": with only %d requests each, one request changing moves a row by %d points, so treat rows as a lead to check, not a measurement"
                             % (per[0], round(100 / per[0]))) if len(per) == 1 and per[0] <= 10 else ""))
                P.append('<div class="card scroll">%s</div>' % change_forest(rows_f, largest, sizes, shown, linked))
                if any(r["status"] != "described" for (c, cond, _), r in shown.items() if c == cfg and cond == largest):
                    P.append('<p class="small">* listed without its full description when everything was installed.</p>')

    if carded:
        def instead(t):
            ms = [r for r in runs if r["config"] == t["config"] and r["target"] == t["target"] and r["condition"] == largest
                  and not r["selected"] and not r.get("extra")]
            c, bi = {}, set()
            for r in ms:
                others = [x for x in r["components"] if x != t["target"]]
                if others:
                    keys = others[:1]
                elif r["miss_class"] == "builtin_only" and r.get("builtins"):
                    keys = ["\x00builtin"]
                    bi |= set(r["builtins"])
                else:
                    keys = [MISS_LABELS.get(r["miss_class"] or "", r["miss_class"] or "?")]
                for k in keys:
                    c[k] = c.get(k, 0) + 1
            if "\x00builtin" in c:
                c["used built-in tools only (%s)" % ", ".join(sorted(bi)[:4])] = c.pop("\x00builtin")
            parts = []
            for k, n in sorted(c.items(), key=lambda kv: (-kv[1], kv[0])):
                if ":" in k:
                    lk = " (look-alike)" if (t["target"], k) in lookalike else ""
                    parts.append("<code>%s</code>%s%s" % (E(_strip(k)), lk, (" ×%d" % n) if n > 1 else ""))
                else:
                    parts.append("%s%s" % (E(k), (" ×%d" % n) if n > 1 else ""))
            return ", ".join(parts[:3]) or "—"

        def trow(t):
            return ['<a href="#%s"><code>%s</code></a>%s' % (anchor(t["target"]), E(_strip(t["target"])), (' <span class="tag">%s</span>' % E(t["config"])) if multi else ""),
                    nw(_of(t.get("alone", "?"))), nw(_of(t.get(largest, "?"))), nw(_pts(t["change"])), instead(t)]
        if worse:
            P.append("<h2>Picked less often with everything installed</h2>")
            P.append(table(["skill or tool", "alone", _cond_words(largest, sizes), "change", "what the agent did instead"], [trow(t) for t in worse], cls="main"))
        if weak:
            P.append("<h2>Missed even when installed alone</h2>")
            P.append("<p>Rarely picked even with nothing else installed. That is a separate problem from a drop, and a skill can have both. "
                     "The runs do not say why; the request cards below list what the agent did instead.</p>")
            P.append(table(["skill or tool", "alone", _cond_words(largest, sizes), "change", "what the agent did instead"], [trow(t) for t in weak], cls="main"))
        if held:
            P.append('<p class="small">The other %d showed no drop on these requests. That is not proof they are reliable: a few requests per skill '
                     'cannot rule out a smaller drop.</p>' % len(held))
        P.append('<p class="small">Counts are planned runs (%d per request in each setup)%s.</p>' % (
            int(plan.get("reps") or 1), "; extra runs from the stability check are shown in their own column below and not counted" if st.get("extra_runs") else ""))
        texts, descs = s.get("request_texts") or {}, s.get("descriptions") or {}
        P.append("<h2>The requests behind these numbers</h2>")
        P.append('<p class="note">Each request, whether the agent picked the right one, and what it did when it did not. '
                 'The description is the text the agent chose from.</p>')
        for t in carded:
            P.append(request_card(t, runs, largest, sizes, texts, descs, lookalike, raw_prefix, multi,
                                  shown.get((t["config"], largest, t["target"]))))

    # ---------------------------------------------------------------- what happened in misses
    if s["misses"]:
        P.append("<h2>What the agent did when it missed</h2>")
        P.append('<div class="card">%s</div>' % miss_chart(s["misses"], sizes, multi))

    # ---------------------------------------------------------------- quick checks (static audit)
    au = s.get("audit")
    if au:
        items = []
        cb, cx, m = au["harness_budgets"]["claude-code"], au["harness_budgets"]["codex"], au["mcp"]
        if not cb["fits"]:
            items.append("The skill list is over Claude Code's budget ({:,} of {:,} characters), so some descriptions are dropped.".format(cb["listing_chars"], cb["budget_chars"]))
        if not cx["fits"]:
            items.append("The skill list is over Codex's budget (≈{:,} of {:,} tokens), so descriptions get shortened.".format(cx["listing_tokens_est"], cx["budget_tokens"]))
        no_when = [r["name"] for r in au["skills"].get("per_skill", []) if any(i.startswith("no-when-to-use") for i in r["issues"])]
        if no_when:
            items.append("%d skill description%s never say%s when to use %s: %s." % (len(no_when), "" if len(no_when) == 1 else "s", "s" if len(no_when) == 1 else "",
                                                                       "it" if len(no_when) == 1 else "them", ", ".join("<code>%s</code>" % E(n) for n in no_when)))
        if au.get("lookalikes"):
            items.append("Look-alike descriptions: %s." % ", ".join("<code>%s</code> and <code>%s</code>" % (E(_strip(p["a"])), E(_strip(p["b"]))) for p in au["lookalikes"][:6]))
        if m.get("tools"):
            items.append("MCP tool definitions come to about {:,} tokens if sent in full ({} tools on {} servers); a harness may load them on demand instead.".format(m["definition_tokens_est"], m["tools"], m["servers"]))
        if items:
            P.append("<h2>Quick checks on the collection</h2><ul class=\"checks\">%s</ul>" % "".join("<li>%s</li>" % x for x in items))

    # ---------------------------------------------------------------- trust line
    if ver.get("checked") or ver.get("without_raw_log"):
        good = verified_ok(ver, s["counts"]["retained"])
        P.append('<p class="trust %s">%s %d of %d kept runs re-checked against their raw logs%s.</p>' % (
            "ok" if good else "warn", "✓" if good else "!", ver.get("matching", 0), s["counts"]["retained"],
            "" if good else "; see Details, Audit trail"))

    # ---------------------------------------------------------------- details
    P.append("<h2>Details</h2>")

    def fold(title, body):
        P.append("<details><summary>%s</summary><div class=\"fold\">%s</div></details>" % (E(title), body))

    rr = []
    for r in s["rates"]:
        rr.append(([nw(E(r["config"]))] if multi else []) + [E(KIND_LABELS.get(r["requests"], r["requests"])), nw(E(cond_label(r["condition"], sizes))), "%d/%d" % (r["k"], r["n"]), str(r.get("n_requests", "")), pc(r["rate"]),
                  nw("%s–%s" % (pc(r["ci_lo"]), pc(r["ci_hi"]))), E(short_method(r["ci_method"])),
                  "%d/%d" % (r["first_batch_k"], r["n"]), "%d (%d with target)" % (r["turn_limited"], r["turn_limited_with_target"])])
    body = table((["configuration"] if multi else []) + ["requests", "installed", "runs picked", "requests", "rate", "95% interval", "method", "first call = target", "hit the turn limit"], rr)
    if s["paired"]:
        body += "<h3>Change on the same requests</h3>" + table(
            (["configuration"] if multi else []) + ["requests", "from", "to", "rates", "change", "95% interval", "requests worse / better / same"],
            [([nw(E(p["config"]))] if multi else []) + [E(KIND_LABELS.get(p.get("requests", "all"), p.get("requests", "all"))),
              nw(E(cond_label(p["from_condition"], sizes))), nw(E(cond_label(p["to_condition"], sizes))),
              nw("%s → %s" % (pc(p["rate_from"]), pc(p["rate_to"]))), pp(p["diff"]),
              nw(("%s to %s" % (pp(p["ci_lo"]), pp(p["ci_hi"]))) if p.get("ci_lo") is not None else "not estimable"),
              "%d / %d / %d" % (p["requests_worse"], p["requests_better"], p["requests_same"])] for p in s["paired"]])
    body += ('<p class="small">Only planned runs count, on requests that ran in every setup; each request weighs the same. '
             'Intervals: requests are resampled %d times (seed %d). When every run agrees, a Wilson interval on the number of requests is used '
             '(repeating a request adds runs, not requests). A change where every request moved the same way has no interval. '
             '“First call = target”: the agent\'s first skill or tool call, before any stand-in result reached it, was the target. pp = percentage points.</p>'
             % (s["bootstrap_resamples"], s["seed"]))
    fold("All numbers, with 95% intervals", body)

    stb = s.get("stability") or {}
    if stb.get("rows"):
        texts_ = s.get("request_texts") or {}
        fold("Stability check: extra runs (%d)" % stb["extra_runs"],
             "<p>Requests whose first result differed between the setups got extra runs in both. They are chosen by their result, "
             "so they are not part of any rate; they show whether a first-run change repeats.</p>" + table(
                 (["configuration"] if multi else []) + ["request", "first run", "extra runs", "the change"],
                 [([E(x["config"])] if multi else []) + [E(texts_.get(x["request_id"], x["request_id"])[:90]), nw(_pts(x["first_change"])),
                   nw(_pts(x["extra_change"])), E(x["verdict"])] for x in stb["rows"]]))

    fold("Every skill and tool", table((["configuration"] if multi else []) + ["target"] + [cond_label(c, sizes) for c in conds],
                                       [([E(t["config"])] if multi else []) + ["<code>%s</code>" % E(_strip(t["target"]))] + [E(t.get(c, "—")) for c in conds] for t in s["per_target"]]))

    if s["misses"]:
        fold("Misses, counted", table((["configuration"] if multi else []) + ["installed", "runs"] + [MISS_LABELS[k] for k in ["selected"] + MISS_CLASSES],
                                      [([E(m["config"])] if multi else []) + [E(cond_label(m["condition"], sizes)), str(m["n"])] + [str(m.get(k, 0)) for k in ["selected"] + MISS_CLASSES]
                                       for m in s["misses"]]))

    if s["controls"]:
        fold("Control requests", "<p><b>negative</b>: requests no installed component should serve; correct = nothing picked. "
             "<b>explicit</b>: requests that name the component; correct = it was picked.</p>" + table(
                 ["configuration", "installed", "control", "correct", "rate", "Wilson 95%", "picked anyway"],
                 [[E(c["config"]), E(cond_label(c["condition"], sizes)), E(c["control"]), "%d/%d" % (c["correct"], c["n"]), pc(c["rate"]),
                   "%s–%s" % (pc(c["wilson_lo"]), pc(c["wilson_hi"])), E(", ".join("%s ×%d" % kv for kv in c["selected_anyway"]) or "—")] for c in s["controls"]]))

    if s["lexical_overlap"]:
        fold("Requests that share a word with the target's name", "<p>Such requests can be matched by wording alone, which makes picking easier. Rates split by that flag:</p>" + table(
            (["configuration"] if multi else []) + ["installed", "shares a name word", "picked", "rate"],
            [([E(o["config"])] if multi else []) + [E(cond_label(o["condition"], sizes)), "yes" if o["request_shares_name_word"] else "no", "%d/%d" % (o["k"], o["n"]), pc(o["rate"])]
             for o in s["lexical_overlap"]]))

    fold("How runs ended", "<p>A run that hit the turn limit stays in the count: if the target was called before the limit, it counts as picked. "
         "Timeouts, rate limits and harness errors are retried and left out of the rates.</p>" + table(
             (["configuration"] if multi else []) + ["installed", "runs", "kept", "finished", "hit the turn limit", "failed attempts (retried)", "all endings"],
             [([E(t["config"])] if multi else []) + [E(cond_label(t["condition"], sizes)), str(t["attempts"]), str(t["retained"]), str(t["completed"]), str(t["turn_limit"]),
               str(t["infra_failed_attempts"]), E(", ".join("%s %d" % kv for kv in t["by_termination"].items()))] for t in s["termination"]]))

    c = s["cost"]
    fold("Cost", "<p>Total recorded: <b>$%.4f</b>%s. %s</p>" % (c["total_usd"], (" (ledger $%.4f)" % c["ledger_total_usd"]) if c["ledger_total_usd"] is not None else "",
         ("%d runs reported no cost." % c["attempts_without_cost"]) if c["attempts_without_cost"] else "") + table(
             (["configuration"] if multi else []) + ["installed", "runs", "total", "per run", "basis"],
             [([E(r["config"])] if multi else []) + [E(cond_label(r["condition"], sizes)), str(r["attempts"]), "$%.4f" % r["total_usd"],
               "—" if r["mean_usd"] is None else "$%.4f" % r["mean_usd"], E("; ".join(r["bases"]))] for r in c["rows"]]))

    rows = []
    for cfg, d in (plan.get("configs") or {}).items():
        resolved = sorted({x.get("model_resolved") for x in s.get("_raw_retained", []) if x["config"] == cfg and x.get("model_resolved")})
        rows.append([E(cfg), E(str(d.get("harness_version") or "not recorded")), E(str(d.get("model_requested") or "default")),
                     E(", ".join(resolved) or "not reported"), E(str(d.get("observation_window", ""))), E(str(d.get("detector", "")))])
    cat = plan.get("catalog") or {}
    stubs = plan.get("stubs") or {}
    meta = [
        ["Installed sets", E(", ".join("%s" % cond_label(cc, sizes) for cc in conds))],
        ["Requests", "%s requests (%s), source <code>%s</code>, sha256 <code>%s</code>" % (
            req.get("n", "?"), E(", ".join("%s %s" % (v, k) for k, v in (req.get("kinds") or {}).items())), E(str(req.get("source"))), E(str(req.get("sha256", "?"))))],
        ["Collection", "%s skills, %s MCP tools, manifest sha256 <code>%s</code>" % (cat.get("n_skills", "?"), cat.get("n_tools", "?"), E(str(cat.get("sha256", "?"))))],
        ["Repetitions / seed", "%s per request · seed %s · %d resamples for intervals" % (plan.get("reps", "?"), s["seed"], s["bootstrap_resamples"])],
        ["Stand-ins", ("style <code>%s</code>; skill body sha256 <code>%s…</code>; tool result sha256 <code>%s…</code>" % (
            E(str(stubs.get("style"))), E(str(stubs["skill_body_sha256"])[:16]), E(str(stubs["tool_result_sha256"])[:16])))
         if stubs.get("skill_body_sha256") else "style <code>%s</code> (texts not recorded)" % E(str(stubs.get("style", "not recorded")))],
        ["Listing budget", E("; ".join(sorted({str(d.get("listing_budget", "harness default")) for d in (plan.get("configs") or {}).values()})))],
        ["Claude Code usage record", E("; ".join(sorted({str(d["usage_record"]) for d in (plan.get("configs") or {}).values() if d.get("usage_record")})) or "not applicable")],
        ["Runs", "%d attempts, %d kept%s" % (s["counts"]["attempts"], s["counts"]["retained"], (" · first %s, last %s" % (started[0], started[-1])) if started else "")],
        ["Generated by", E("fittingroom %s%s · Python %s · %s" % (plan.get("fittingroom_version", "?"),
                                                             (" · imported from %s" % (plan.get("imported_from") or {}).get("file")) if plan.get("imported_from") else "",
                                                             plan.get("python", "not recorded"), plan.get("platform", "not recorded")))],
    ]
    fold("Setup: versions, hashes, seed", (table(["configuration", "harness version", "model requested", "model reported", "observation window", "detection rule"], rows) if rows else "") + table(["", ""], meta))

    if ver.get("checked"):
        body = '<p>Re-parsed %d raw logs with the current detectors: %d match the recorded detection and score; %d mismatch; %d raw logs changed since recording.</p>' % (
            ver["checked"], ver["matching"], len(ver["mismatches"]), len(ver.get("raw_hash_mismatch") or []))
        if ver["mismatches"]:
            body += table(["run", "problems"], [[E(x["attempt_id"]), E("; ".join(x["problems"]))] for x in ver["mismatches"][:50]])
    else:
        body = "<p>%s</p>" % E(ver.get("note", "No raw logs to re-check."))
    fold("Audit trail", body)

    fold("Method and limits", "<ul>%s</ul>" % "".join("<li>%s</li>" % x for x in [
        "<b>Picking, not quality.</b> Skill bodies were replaced by a stand-in and MCP tools answered with a stand-in result; nothing was executed and answers were not graded.",
        "<b>How a pick is detected.</b> Claude Code: a <code>Skill</code> or <code>mcp__…</code> tool call. Codex: a command that reads <code>skills/&lt;name&gt;/SKILL.md</code> (a proxy). Custom agents: their recorded tool calls.",
        "<b>Turn limits differ by harness</b> and are listed under Setup; compare agents with that in mind.",
        "<b>Intervals</b> describe variation over these requests; they do not cover other requests or other collections. With a few requests per skill, a skill's row is a lead to check, not a measurement.",
        "<b>Which runs count.</b> The planned runs only, on requests that ran in every setup. Extra runs from the stability check are reported apart.",
        "<b>Invocation settings are kept.</b> Stand-ins copy a skill's name, description, <code>when_to_use</code> and who may invoke it (<code>disable-model-invocation</code>, <code>user-invocable</code>, Codex <code>agents/openai.yaml</code>); its body, scripts and hooks are not copied.",
        "<b>Minimal context.</b> Runs happen in an empty folder; requests that mention files refer to files that do not exist.",
        "<b>What the agent was shown</b> is read from the first request the harness sends, captured by a local stand-in for the model API before the runs (no model is called). It covers skills, not MCP tools.",
        "<b>Claude Code&#39;s usage record.</b> Claude Code remembers how often each skill is used and keeps the descriptions of the most-used ones when the listing is too long. Setup says whether the runs used a copy of that record or the real one.",
    ]))

    rr = []
    for r in sorted(runs, key=lambda x: (x["config"], x["condition"], x["request_id"], x["rep"])):
        raw = r.get("raw_log")
        link = ('<a href="%s/%s">%s</a>%s' % (E(raw_prefix), E(raw), "log", (" lines " + ", ".join(map(str, r["evidence_lines"]))) if r["evidence_lines"] else "")) if raw else "—"
        rr.append(([E(r["config"])] if multi else []) + [E(cond_label(r["condition"], sizes)), E(r["request_id"]),
                   "yes" if r["selected"] else ("correct" if r.get("correct_negative") else "no"),
                   E(MISS_LABELS.get(r["miss_class"] or "", "—") if not r["selected"] else "—"),
                   E(", ".join(_strip(x) for x in r["components"]) or "—"), E(", ".join(r["builtins"]) or "—"), link])
    fold("Every run (%d), with links to raw logs" % len(runs), table((["configuration"] if multi else []) + ["installed", "request", "picked", "if not", "skills/tools called", "built-ins", "raw log"], rr))
    P.append('<p class="small">Every table is also in this folder as CSV, and everything is in summary.json. '
             'Made with Fitting Room %s%s, an open-source test bench for skill and MCP tool selection.</p>' % (
                 E(__version__), (" (runs recorded with %s)" % E(str(plan["fittingroom_version"]))) if plan.get("fittingroom_version") not in (None, __version__) else ""))
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>Fitting Room report</title><style>%s</style></head><body><main>%s</main><div id="tip"></div><script>%s</script></body></html>'
            % (CSS, "\n".join(P), JS))


def write_report(run_dir: str, out_dir: Optional[str] = None, seed: Optional[int] = None, resamples: Optional[int] = None) -> dict:
    out_dir = out_dir or os.path.join(run_dir, "report")
    os.makedirs(out_dir, exist_ok=True)
    kw = {}
    if seed is not None:
        kw["seed"] = seed
    if resamples is not None:
        kw["b"] = resamples
    s = summarize(run_dir, **kw)
    retained, _ = retain(load_attempts(run_dir))
    s["_raw_retained"] = retained
    ver = verify(run_dir, retained)
    prefix = os.path.relpath(os.path.abspath(run_dir), os.path.abspath(out_dir)).replace(os.sep, "/")
    html_text = render_html(s, ver, prefix)
    s.pop("_raw_retained")
    s["verification"] = ver
    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as fh:
        fh.write(html_text)
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(scrub_home(s), fh, indent=1, default=str)
    write_csv(os.path.join(out_dir, "rates.csv"), s["rates"])
    write_csv(os.path.join(out_dir, "paired.csv"), s["paired"])
    write_csv(os.path.join(out_dir, "misses.csv"), s["misses"])
    write_csv(os.path.join(out_dir, "per_target.csv"), s["per_target"])
    write_csv(os.path.join(out_dir, "at_risk.csv"), s["at_risk"])
    write_csv(os.path.join(out_dir, "controls.csv"), s["controls"])
    write_csv(os.path.join(out_dir, "termination.csv"), s["termination"])
    write_csv(os.path.join(out_dir, "cost.csv"), s["cost"]["rows"])
    write_csv(os.path.join(out_dir, "runs.csv"), s["runs"])
    return {"out_dir": out_dir, "verification": ver, "retained": s["counts"]["retained"]}
