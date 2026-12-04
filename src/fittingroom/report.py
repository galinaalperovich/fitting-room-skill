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

REPO_URL = "https://github.com/galinaalperovich/fitting-room-skill"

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
header{margin-bottom:6px}.brand{font-size:16px;color:var(--ink);margin:0 0 10px}.brand b{color:var(--pick);font-weight:700;letter-spacing:.01em}.brand a{color:var(--ink);text-decoration-color:var(--muted)}.brand .sep{margin:0 .4em;color:var(--muted)}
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

:root{--up:#1a9466;--down:#d0452c;--same:#8a8f98;--pick:#14796f;--oth:#6f7a87;--oth2:#a3acb7;--bi:#d3d9df;--none:#e9ecef}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--up:#33c08a;--down:#f06a50;--same:#9aa0a8;--pick:#2a9d8f;--oth:#b4bdc7;--oth2:#7d8893;--bi:#4b535c;--none:#33383e}}
:root[data-theme="dark"]{--up:#33c08a;--down:#f06a50;--same:#9aa0a8;--pick:#2a9d8f;--oth:#b4bdc7;--oth2:#7d8893;--bi:#4b535c;--none:#33383e}
.ar{stroke-width:2.4}.ar.down{stroke:var(--down)}.ar.up{stroke:var(--up)}.ar.same{stroke:var(--same)}
.mk-down{fill:var(--down)}.mk-up{fill:var(--up)}.mk-same{fill:var(--same)}
.d-a{fill:var(--surface);stroke-width:2.4}.d-b{stroke:var(--surface);stroke-width:1.5}
.d-a.down{stroke:var(--down)}.d-a.up{stroke:var(--up)}.d-a.same{stroke:var(--same)}.d-b.down{fill:var(--down)}.d-b.up{fill:var(--up)}.d-b.same{fill:var(--same)}
.val2{font-variant-numeric:tabular-nums;fill:var(--ink)}
.m-selected{fill:var(--pick);background:var(--pick)}.m-other_skill{fill:var(--oth);background:var(--oth)}.m-other_tool{fill:var(--oth2);background:var(--oth2)}
.m-builtin_only{fill:var(--bi);background:var(--bi)}.m-no_tool_call{fill:var(--none);background:var(--none)}
.m-turn_limit_no_component{background:repeating-linear-gradient(45deg,var(--none),var(--none) 2px,var(--oth2) 2px,var(--oth2) 3px)}
.m-bg{fill:var(--none)}.m-hl{stroke:var(--oth2);stroke-width:1.5}.seglbl{font-size:12px;font-weight:600;fill:var(--ink)}.seglbl.on-dark{fill:#fff}
.lead{font-size:16px;color:var(--ink);margin:12px 0 0}.muted{color:var(--muted);font-size:13px;margin:6px 0 0}
details.tc{border:1px solid var(--rule);border-radius:10px;background:var(--surface);padding:0 14px;margin:8px 0}
details.tc>summary{padding:11px 0;font-weight:400;display:flex;flex-wrap:wrap;gap:4px 12px;align-items:baseline;list-style:none}
details.tc>summary::-webkit-details-marker{display:none}details.tc>summary::before{content:"▸";color:var(--muted)}details.tc[open]>summary::before{content:"▾"}
details.tc>summary code{font-size:14px;font-weight:600;background:none;padding:0}.sumtxt{color:var(--ink2);font-size:13px}
details.tc[open]{padding-bottom:12px}.nx{font-size:13px;margin:10px 0 0;padding:10px 12px;background:var(--bg);border-radius:8px}.nx p{margin:2px 0;color:var(--ink)}
h2 .count{font-weight:400;color:var(--muted);font-size:15px}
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


def arrow_chart(groups, legend_b: str, right_head: str = "") -> str:
    """Rows of arrows from a hollow dot (alone) to a filled dot (more installed), as in the study's figures.
    Red when it went down, green when it went up, grey when it did not move. groups = [(title or None, rows)],
    row = {"label", "a", "b", "right", "tip", "mono", "href"}."""
    rows_all = [r for _, g in groups for r in g]
    if not rows_all:
        return ""
    W, rh = 720, 30
    mono = any(r.get("mono") for r in rows_all)
    L = min(300, max(110, int((7.3 if mono else 7.8) * max(len(r["label"]) for r in rows_all)) + 28))
    R = 118
    x0, x1 = L + 10, W - R - 14
    x = lambda v: x0 + (x1 - x0) * v
    out, y = [], 66
    defs = "".join('<marker id="ah-%s" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="4.5" markerHeight="4.5" orient="auto">'
                   '<path d="M0,0 L10,5 L0,10 z" class="mk-%s"/></marker>' % (k, k) for k in ("down", "up", "same"))
    out.append('<defs>%s</defs>' % defs)
    ex = x0 + 4
    out.append('<circle class="d-b same" cx="%.1f" cy="16" r="6"/><line class="ar same" x1="%.1f" y1="16" x2="%.1f" y2="16" marker-end="url(#ah-same)"/>'
               '<circle class="d-a same" cx="%.1f" cy="16" r="6"/><text class="lbl" x="%.1f" y="20">from alone (hollow) to %s (filled)</text>'
               % (ex, ex + 52, ex + 10, ex + 60, ex + 76, E(legend_b)))
    for g in (0, .25, .5, .75, 1):
        out.append('<text class="axis" x="%.1f" y="50" text-anchor="middle">%d%%</text>' % (x(g), g * 100))
    if right_head:
        out.append('<text class="axis" x="%d" y="50">%s</text>' % (W - R + 4, E(right_head)))
    grid_top = 58
    for title, g in groups:
        if title:
            y += 6
            out.append('<text class="lbl strong" x="8" y="%d">%s</text>' % (y + 4, E(title)))
            y += 24
        for r in g:
            a, b = r["a"], r["b"]
            k = "same" if abs(b - a) < 0.005 else ("down" if b < a else "up")
            body = ['<rect x="0" y="%.1f" width="%d" height="%d" fill="transparent"/>' % (y - rh / 2, W, rh)]
            body.append('<text class="lbl%s" x="%d" y="%d" text-anchor="end" dy="4">%s</text>' % (" mono" if r.get("mono") else " strong", L - 4, y, E(r["label"])))
            if k != "same":
                tip_x = x(b) + (9 if b < a else -9)
                if abs(tip_x - x(a)) > 9:
                    body.append('<line class="ar %s" x1="%.1f" y1="%d" x2="%.1f" y2="%d" marker-end="url(#ah-%s)"/>' % (k, x(a) + (6 if b < a else -6), y, tip_x, y, k))
            body.append('<circle class="d-a %s" cx="%.1f" cy="%d" r="6"/>' % (k, x(a), y))
            body.append('<circle class="d-b %s" cx="%.1f" cy="%d" r="6"/>' % (k, x(b), y))
            body.append('<text class="lbl val2" x="%d" y="%d" dy="4">%s</text>' % (W - R + 4, y, r["right"]))
            g_ = '<g class="hit row" tabindex="0" data-tip="%s">%s</g>' % (E(r.get("tip", "")), "".join(body))
            out.append(('<a href="#%s">%s</a>' % (r["href"], g_)) if r.get("href") else g_)
            y += rh
        y += 4
    grid = "".join('<line class="grid" x1="%.1f" x2="%.1f" y1="%d" y2="%d"/>' % (x(g), x(g), grid_top, y - 8) for g in (0, .25, .5, .75, 1))
    return ('<svg class="chart" viewBox="0 0 %d %d" role="img" aria-label="Pick rate alone and %s, one arrow per row">%s%s</svg>'
            % (W, y + 4, E(legend_b), grid, "".join(out)))


MISS_ORDER = ["selected", "other_skill", "other_tool", "builtin_only", "no_tool_call", "turn_limit_no_component"]
MISS_SHORT = {"selected": "picked the right one", "other_skill": "picked another skill", "other_tool": "picked another MCP tool",
              "builtin_only": "used only built-in tools", "no_tool_call": "answered without a tool", "turn_limit_no_component": "ran out of turns"}


def miss_bars(misses: List[dict], sizes: dict, multi: bool = False) -> str:
    """One stacked bar per setup: what every run ended up doing."""
    if not misses:
        return ""
    W, L, R, bh, gap = 720, 150, 60, 34, 14
    pw = W - L - R
    present = [k for k in MISS_ORDER if any(m.get(k) for m in misses)]
    legend = "".join('<span class="key"><i class="sw m-%s"></i>%s</span>' % (k, E(MISS_SHORT[k])) for k in present)
    out = ['<svg class="chart" viewBox="0 0 %d %d" role="img" aria-label="What each run did, per setup">' % (W, len(misses) * (bh + gap) + 6),
           '<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
           '<rect width="6" height="6" class="m-bg"/><line x1="0" y1="0" x2="0" y2="6" class="m-hl"/></pattern></defs>']
    for i, m in enumerate(misses):
        yy = 4 + i * (bh + gap)
        lab = ("%s · " % _short(m["config"]) if multi else "") + _cond_words(m["condition"], sizes)
        out.append('<text class="lbl strong" x="%d" y="%d" text-anchor="end">%s</text>' % (L - 12, yy + bh / 2 + 5, E(lab)))
        xx = L
        for k in present:
            v = m.get(k, 0)
            if not v:
                continue
            w = pw * v / m["n"]
            tip = "%s: %s in %d of %d runs (%s)" % (_cond_words(m["condition"], sizes), MISS_SHORT[k], v, m["n"], pc0(v / m["n"]))
            fill = 'fill="url(#hatch)"' if k == "turn_limit_no_component" else 'class="m-%s"' % k
            out.append('<rect %s tabindex="0" data-tip="%s" x="%.1f" y="%d" width="%.1f" height="%d" rx="3"/>' % (fill, E(tip), xx, yy, max(0.5, w - 2), bh))
            if w > 40:
                out.append('<text class="seglbl %s" x="%.1f" y="%d" text-anchor="middle">%s</text>' % ("on-dark" if k in ("selected", "other_skill") else "", xx + (w - 2) / 2, yy + bh / 2 + 5, pc0(v / m["n"])))
            xx += w
        out.append('<text class="axis" x="%d" y="%d">%d runs</text>' % (L + pw + 8, yy + bh / 2 + 4, m["n"]))
    out.append("</svg>")
    return '<div class="legend">%s</div>%s' % (legend, "\n".join(out))


def _pts(v: float) -> str:
    """Change in percentage points with a real minus sign: −67, 0, +33."""
    n = round(100 * v)
    return "0" if n == 0 else ("+%d" % n if n > 0 else "−%d" % -n)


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


def _miss_summary(misses: List[dict], tid: str, lookalike: set, limit: int = 3) -> str:
    """'5 used built-in tools, 1 picked interview-me' for a set of missed runs (HTML)."""
    c = {}
    for r in misses:
        others = [x for x in r["components"] if x != tid]
        if others:
            k = "picked <code>%s</code>%s" % (E(_strip(others[0])), " (look-alike)" if (tid, others[0]) in lookalike else "")
        else:
            k = {"builtin_only": "used built-in tools", "turn_limit_no_component": "ran out of turns",
                 "no_tool_call": "answered without a tool"}.get(r["miss_class"] or "", E(r["miss_class"] or "?"))
        c[k] = c.get(k, 0) + 1
    return ", ".join("%d %s" % (n, k) for k, n in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[:limit])


def request_card(t: dict, runs: List[dict], largest: str, sizes: dict, texts: dict, descs: dict, lookalike: set,
                 raw_prefix: str, multi: bool, listed: Optional[dict] = None) -> str:
    """One skill or tool, folded: a one-line summary; open it for the description, every request and a next test."""
    tid, cfg = t["target"], t["config"]
    allr = [r for r in runs if r["config"] == cfg and r["target"] == tid and r["condition"] in ("alone", largest)]
    mine = [r for r in allr if not r.get("extra")]
    extra = [r for r in allr if r.get("extra")]
    req_ids = sorted({r["request_id"] for r in mine}, key=lambda q: (len(q), q))
    full_miss = [r for r in mine if r["condition"] == largest and not r["selected"]]
    alone_miss = [r for r in mine if r["condition"] == "alone" and not r["selected"]]
    ms = _miss_summary(full_miss or alone_miss, tid, lookalike)
    summary = '<summary><code>%s</code><span class="sumtxt">%s → %s%s</span>%s</summary>' % (
        E(_strip(tid)), E(t.get("alone", "?")), E(t.get(largest, "?")), (" · misses: " + ms) if ms else "",
        (' <span class="tag">%s</span>' % E(cfg)) if multi else "")
    d = descs.get(tid, "")
    desc = ('<p class="desc" title="%s">“%s”</p>' % (E(" ".join(d.split())), E(_excerpt(d, 180)))) if d else ""
    if listed and listed["status"] != "described":
        desc += '<p class="desc warn">In the skill list with everything installed: <b>%s</b>.</p>' % E(listed["status"])
    alts = sorted({a for r in mine for a in (r.get("accept") or []) if a != tid})
    if alts:
        desc += '<p class="desc">Also counted as right: %s.</p>' % ", ".join("<code>%s</code>" % E(_strip(a)) for a in alts)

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
        for label, rs in (("alone", ra), (_n_label(largest, sizes), rb)):
            for r in rs:
                if not r["selected"]:
                    log = (' <a href="%s/%s">log</a>' % (E(raw_prefix), E(r["raw_log"]))) if r.get("raw_log") else ""
                    what.append("%s%s%s" % (("%s: " % E(label)) if ra and rb else "", _run_what(r, tid, lookalike), log))
        xcell = ("%d/%d → %d/%d" % (sum(r["selected"] for r in xa), len(xa), sum(r["selected"] for r in xb), len(xb))) if (xa or xb) else ""
        rows.append('<tr><td>%s</td><td class="c">%s</td><td class="c">%s</td>%s<td class="small">%s</td></tr>' % (
            E(texts.get(q, q)), mark(ra), mark(rb), ('<td class="c small">%s</td>' % xcell) if extra else "", "<br>".join(what)))
    tbl = ('<div class="tw"><table class="reqs"><tr><th>request</th><th class="c">alone</th><th class="c">%s</th>%s<th>when missed</th></tr>%s</table></div>'
           % (E(_n_label(largest, sizes)), '<th class="c" title="stability-check runs, alone → full; not in the rates">re-runs</th>' if extra else "", "".join(rows)))
    hint = '<div class="nx">%s</div>' % what_to_try(tid, mine, largest, listed, lookalike, d, t.get("change"))
    return '<details class="tc" id="%s">%s%s%s%s</details>' % (anchor(tid), summary, desc, hint, tbl)


def what_to_try(tid: str, mine: List[dict], largest: str, listed: Optional[dict], lookalike: set, desc: str = "",
                change: Optional[float] = None) -> str:
    """Seen / maybe / try, in three short lines. The runs show what the agent did, not why, so no cause is stated
    as fact, and one look-alike pick never leads to removing a skill."""
    thing = "tool" if tid.startswith("tool:") else "skill"
    alone = [r for r in mine if r["condition"] == "alone"]
    full = [r for r in mine if r["condition"] == largest]
    ka, na = sum(r["selected"] for r in alone), len(alone)
    misses = [r for r in full if not r["selected"]]
    others = {}
    for r in misses:
        for x in r["components"][:1]:
            if x != tid:
                others[x] = others.get(x, 0) + 1
    n_other = sum(others.values())
    n_self = sum(1 for r in misses if not r["components"])
    rerun = "rerun the same requests into a new folder and compare"

    def out(seen, why, test):
        return ("<p><b>Seen:</b> %s</p>" % seen if seen else "") + "<p><b>Maybe:</b> %s</p><p><b>Next test:</b> %s</p>" % (why, test)

    if listed and listed["status"] in ("name only", "not listed", "description cut"):
        return out("listed as <i>%s</i> with everything installed." % E(listed["status"]),
                   "without its description it can only be picked by name.",
                   "raise <code>--listing-budget</code> or install fewer skills, then %s." % rerun)
    if na and ka / na < 0.5:
        ms = _miss_summary([r for r in alone if not r["selected"]], tid, lookalike)
        return out("picked in %d of %d runs even when it was the only %s installed%s." % (ka, na, thing, ("; misses: " + ms) if ms else ""),
                   "the description does not match how these requests are worded, or they can be done without it.",
                   "check the requests really need it; if so, say when to use it in the description and %s." % rerun)
    if change is not None and change < 0 and misses:
        seen = None  # the card's summary line already lists the misses
        if n_other > n_self:
            top = max(others.items(), key=lambda kv: kv[1])[0]
            return out(seen, "<code>%s</code> may fit these requests too." % E(_strip(top)),
                       "if it is fine too, add it to <code>accept</code>; if not, make each description say when to use it, then %s." % rerun)
        return out(seen, "the logs do not say why; with more installed it did the work itself.",
                   "try one change (a clear “Use when …”, or fewer %ss installed) and %s." % (thing, rerun))
    return out("no clear change on these requests.", "nothing to suggest.", "none.")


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
    """One short line above the result: complete or not, what it rests on, whether the logs were checked."""
    st = s.get("status") or {}
    retained = s["counts"]["retained"]
    state = st.get("state", "complete")
    good_v = verified_ok(ver, retained) or (not ver.get("checked") and not ver.get("without_raw_log"))
    pr = st.get("paired_requests") or {}
    n = min(pr.values()) if pr else st.get("natural_requests", 0)
    bits = ["%d requests" % n]
    if st.get("planned_runs") is not None:
        bits.append("%d runs%s" % (st["planned_done"], (" + %d re-runs" % st["extra_runs"]) if st.get("extra_runs") else ""))
    if ver.get("checked") and good_v:
        bits.append("all %d checked against their raw logs" % retained)
    if state == "complete" and good_v:
        return '<p class="status"><b class="st okc">✓ Complete</b> · %s</p>' % E(" · ".join(bits))
    word = {"partial": "Partial run", "no comparison": "No comparison possible", "empty": "No runs"}.get(state, "Complete, but not fully verified")
    why = []
    if st.get("planned_missing"):
        why.append("%d of %d planned runs missing (%s)" % (st["planned_missing"], st["planned_runs"],
                                                         ", ".join("%d %s" % (k, _cond_words(c, sizes)) for c, k in sorted(st["missing_by_condition"].items()))))
    if st.get("failed_jobs"):
        why.append("%d failed every attempt" % st["failed_jobs"])
    if state == "partial":
        why.append("rates use only requests that ran in every setup; re-run the same command to finish")
    if state == "no comparison":
        why.append("no request ran in every setup")
    if not good_v:
        why.append("%d of %d runs match their raw logs%s; see Details, Audit trail" % (
            ver.get("matching", 0), retained, (", %d logs missing" % ver["without_raw_log"]) if ver.get("without_raw_log") else ""))
    return '<p class="status bad"><b class="st">%s.</b> %s.</p>' % (E(word), E("; ".join(why)))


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
    # the tool's name and repository stay on screen, so a screenshot of the report says where it came from
    P.append('<header><p class="brand"><b>Fitting Room Report</b> <span class="sep">·</span> '
             '<a href="%s">%s</a></p>' % (REPO_URL, REPO_URL.split("://", 1)[1]))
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

    # ---------------------------------------------------------------- status
    P.append(status_block(s, ver, sizes))
    st = s.get("status") or {}
    shown = {(r["config"], r["condition"], r["target"]): r for r in (s.get("listing") or [])}
    compare = bool("alone" in conds and largest and largest != "alone")
    win = next((d.get("observation_window") for d in (plan.get("configs") or {}).values() if d.get("observation_window")), "")
    turns = win.split()[-1] if str(win).startswith("--max-turns") else None

    # ---------------------------------------------------------------- the answer
    for cfg in configs:
        pr = next((p for p in s["paired"] if p["config"] == cfg and p.get("requests", "all") == "all"
                   and p["from_condition"] == "alone" and p["to_condition"] == largest), None)
        P.append('<section class="answer">')
        if multi:
            P.append('<p class="cfg">%s</p>' % E(_agent_text(cfg, plan)))
        if pr and compare:
            P.append('<div class="nums"><div><span class="big">%s</span><span class="cap">alone</span></div><div class="arrow">→</div>'
                     '<div><span class="big">%s</span><span class="cap">%s</span></div></div>' % (pc0(pr["rate_from"]), pc0(pr["rate_to"]), E(_cond_words(largest, sizes))))
            P.append('<p class="lead">The agent picked the right skill or tool <b>%s points %s</b> often with everything installed '
                     '<span class="small">(95%% interval %s)</span>. %d requests got worse, %d better.</p>'
                     % (_pts(abs(pr["diff"])).lstrip("+"), "less" if pr["diff"] < 0 else "more", ci_pp(pr["ci_lo"], pr["ci_hi"]),
                        pr["requests_worse"], pr["requests_better"]))
            stb = s.get("stability") or {}
            if stb.get("requests"):
                P.append('<p class="muted">Re-run check: of the %d requests that changed, the change repeated in %d.</p>' % (stb["requests"], stb["held"]))
        elif compare:
            P.append("<p><b>No comparison:</b> no request ran in both setups.</p>")
            P.append("<ul>%s</ul>" % "".join("<li>%s: %d of %d runs picked the right one</li>" % (
                E(_cond_words(c, sizes)), sum(r["selected"] for r in runs if r["config"] == cfg and r["condition"] == c and not r.get("extra") and r["kind"] in ("skill", "tool")),
                sum(1 for r in runs if r["config"] == cfg and r["condition"] == c and not r.get("extra") and r["kind"] in ("skill", "tool"))) for c in conds if c != "none"))
        else:
            r0 = next((r for r in s["rates"] if r["config"] == cfg and r["requests"] == "all"), None)
            if r0:
                P.append('<div class="nums"><div><span class="big">%s</span><span class="cap">picked the right one</span></div></div>' % pc0(r0["rate"]))
        P.append("</section>")
    if s.get("explicit_only"):
        P.append('<p class="muted">Not tested (set to run only when called by name): %s.</p>' % ", ".join("<code>%s</code>" % E(_strip(x)) for x in s["explicit_only"]))

    # ---------------------------------------------------------------- skills vs tools
    two = [c for c in conds if c != "none"]
    if len(two) == 2 and two[0] == "alone":
        for cfg in configs:
            rows = []
            for k in ("all", "skill", "tool"):
                ra = next((r for r in s["rates"] if r["config"] == cfg and r["requests"] == k and r["condition"] == "alone"), None)
                rb = next((r for r in s["rates"] if r["config"] == cfg and r["requests"] == k and r["condition"] == two[1]), None)
                if ra and rb:
                    rows.append({"label": KIND_LABELS.get(k, k), "a": ra["rate"], "b": rb["rate"], "right": "%s → <tspan class=\"pts\">%s</tspan>" % (pc0(ra["rate"]), pc0(rb["rate"])),
                                 "tip": "%s: %s alone, %s %s (%d requests)" % (KIND_LABELS.get(k, k), pc(ra["rate"]), pc(rb["rate"]), _cond_words(two[1], sizes), ra["n_requests"])})
            if len(rows) > 1:
                P.append("<h2>Skills and MCP tools%s</h2>" % (" · %s" % E(_agent_text(cfg, plan)) if multi else ""))
                P.append('<div class="card">%s</div>' % arrow_chart([(None, rows)], _cond_words(two[1], sizes), "alone → " + _n_label(two[1], sizes)))
    elif conds:
        P.append('<div class="card">%s</div>' % rate_chart(s["rates"], conds, sizes, configs))

    # ---------------------------------------------------------------- what the agent did
    if s["misses"]:
        P.append("<h2>What the agent did</h2>")
        P.append('<div class="card">%s</div>' % miss_bars(s["misses"], sizes, multi))
        if any(m.get("builtin_only") for m in s["misses"]):
            P.append('<p class="muted">“Used only built-in tools” means it did the work itself (Read, Grep, Bash …) instead of calling a skill or tool. '
                     'The test folder is empty, so that often means searching for files that are not there.</p>')

    # ---------------------------------------------------------------- skill by skill
    worse, weak, held = [], [], []
    if compare:
        for t in s["per_target"]:
            if "change" not in t:
                continue
            if t["change"] < 0:
                worse.append(t)
            elif t.get("rate_alone", 1) < 0.5:
                weak.append(t)
            else:
                held.append(t)
        worse.sort(key=lambda t: (t["change"], t["target"]))
        weak.sort(key=lambda t: (t.get("rate_alone", 0), t["target"]))
        for cfg in configs:
            rows_f = [t for t in s["per_target"] if t["config"] == cfg and "change" in t]
            if len(rows_f) < 2:
                continue
            groups = []
            carded = {t["target"] for t in worse + weak if t["config"] == cfg}
            for kind, title in (("skill", "Skills"), ("tool", "MCP tools")):
                g = sorted([t for t in rows_f if t["target"].startswith(kind + ":")],
                           key=lambda t: (t["change"], -t.get("rate_alone", 0), t["target"]))
                rows = []
                for t in g:
                    li = shown.get((cfg, largest, t["target"]))
                    cut = bool(li and li["status"] != "described")
                    rows.append({"label": _strip(t["target"]) + (" *" if cut else ""), "a": t["rate_alone"], "b": t["rate_" + largest], "mono": True,
                                 "right": "%s → <tspan class=\"pts\">%s</tspan>" % (E(t.get("alone", "?")), E(t.get(largest, "?"))),
                                 "href": anchor(t["target"]) if t["target"] in carded else None,
                                 "tip": "%s: %s alone, %s %s. Change %s points, 95%% interval %s.%s" % (
                                     _strip(t["target"]), _of(t.get("alone", "?")), _of(t.get(largest, "?")), _cond_words(largest, sizes),
                                     _pts(t["change"]), ci_pp(t.get("change_lo"), t.get("change_hi")), (" Listed as %s." % li["status"]) if cut else "")})
                if rows:
                    groups.append((title, rows))
            P.append("<h2>Skill by skill%s</h2>" % (" · %s" % E(_agent_text(cfg, plan)) if multi else ""))
            per = sorted({t["change_pairs"] for t in rows_f})
            P.append('<div class="card">%s</div>' % arrow_chart(groups, _cond_words(largest, sizes), "alone → " + _n_label(largest, sizes)))
            notes = []
            if len(per) == 1 and per[0] <= 10:
                notes.append("%d requests each, so one request moves a row by %d points: treat a row as a lead, not a measurement" % (per[0], round(100 / per[0])))
            notes.append("hover a row for its 95% interval; click a red one for its requests")
            if any(r["status"] != "described" for (c, cond, _), r in shown.items() if c == cfg and cond == largest):
                notes.append("* listed without its full description")
            P.append('<p class="muted">%s.</p>' % E("; ".join(notes)).capitalize())

    # ---------------------------------------------------------------- the ones to look at
    texts, descs = s.get("request_texts") or {}, s.get("descriptions") or {}
    for title, group, intro in (("Picked less often with everything installed", worse, ""),
                                ("Weak even when installed alone", weak, "Rarely picked even with nothing else installed: a separate problem from a drop.")):
        if not group:
            continue
        P.append('<h2>%s <span class="count">%d</span></h2>' % (E(title), len(group)))
        if intro:
            P.append('<p class="muted">%s</p>' % E(intro))
        for t in group:
            P.append(request_card(t, runs, largest, sizes, texts, descs, lookalike, raw_prefix, multi, shown.get((t["config"], largest, t["target"]))))
    if held and (worse or weak):
        P.append('<p class="muted">The other %d showed no drop here, which does not prove they are reliable.</p>' % len(held))

    P.append('<p class="note"><b>What this measures:</b> whether the agent called the right skill or MCP tool%s, not whether the answer was good. '
             'Skills and tools were stand-ins in an empty folder, so compare the two setups with each other, not with daily use.</p>'
             % (" within %s turns" % turns if turns else ""))

    # ---------------------------------------------------------------- details
    P.append("<h2>Details</h2>")

    def fold(title, body):
        P.append("<details><summary>%s</summary><div class=\"fold\">%s</div></details>" % (E(title), body))

    if largest:
        lines = []
        for cfg in configs:
            rows_l = [r for (c, cond, _), r in shown.items() if c == cfg and cond == largest]
            if rows_l:
                bad = sorted(_strip(r["target"]) for r in rows_l if r["status"] != "described")
                lines.append("<p>%s%s, the skill list had %s entries, %s with a description. %s</p>" % (
                    ("<b>%s</b>: " % E(cfg)) if multi else "", E(_cond_words(largest, sizes)).capitalize(), "{:,}".format(rows_l[0]["entries"]),
                    "{:,}".format(rows_l[0]["entries_with_description"]),
                    ("Tested skills without a full description: %s." % ", ".join("<code>%s</code>" % E(x) for x in bad)) if bad
                    else "Every tested skill was listed with its description."))
        if lines:
            fold("What the agent was shown", "".join(lines) + '<p class="small">Read from the first request the harness sends, captured by a local stand-in for the model API (no model called). Skills only.</p>')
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
            items.append("Descriptions that never say when to use the skill: %s." % ", ".join("<code>%s</code>" % E(n) for n in no_when))
        if au.get("lookalikes"):
            items.append("Look-alike descriptions: %s." % ", ".join("<code>%s</code> and <code>%s</code>" % (E(_strip(p["a"])), E(_strip(p["b"]))) for p in au["lookalikes"][:6]))
        if m.get("tools"):
            items.append("MCP tool definitions: about {:,} tokens if sent in full ({} tools on {} servers).".format(m["definition_tokens_est"], m["tools"], m["servers"]))
        if items:
            fold("Quick checks on the collection (wording heuristics)", "<ul class=\"checks\">%s</ul>" % "".join("<li>%s</li>" % x for x in items))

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
    n_alt = sum((r.get("via_alternative") or 0) for r in s["rates"] if r["requests"] == "all")
    if n_alt:
        body += '<p class="small">%d run%s counted as right because an accepted alternative was picked, not the named target (marked * in the request tables).</p>' % (n_alt, "" if n_alt == 1 else "s")
    body += ('<p class="small">Only planned runs count, on requests that ran in every setup; each request weighs the same. '
             'Intervals: requests are resampled %d times (seed %d). When every run agrees, a Wilson interval on the number of requests is used '
             '(repeating a request adds runs, not requests). A change where every request moved the same way has no interval. '
             '“First call = target”: the agent\'s first skill or tool call, before any stand-in result reached it, was the target. pp = percentage points.</p>'
             % (s["bootstrap_resamples"], s["seed"]))
    if s["lexical_overlap"]:
        body += ("<h3>Requests that share a word with the target's name</h3><p class=\"small\">These can be matched by wording alone.</p>" + table(
            (["configuration"] if multi else []) + ["installed", "shares a name word", "picked", "rate"],
            [([E(o["config"])] if multi else []) + [E(cond_label(o["condition"], sizes)), "yes" if o["request_shares_name_word"] else "no", "%d/%d" % (o["k"], o["n"]), pc(o["rate"])]
             for o in s["lexical_overlap"]]))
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

    if s["controls"]:
        fold("Control requests", "<p><b>negative</b>: requests no installed component should serve; correct = nothing picked. "
             "<b>explicit</b>: requests that name the component; correct = it was picked.</p>" + table(
                 ["configuration", "installed", "control", "correct", "rate", "Wilson 95%", "picked anyway"],
                 [[E(c["config"]), E(cond_label(c["condition"], sizes)), E(c["control"]), "%d/%d" % (c["correct"], c["n"]), pc(c["rate"]),
                   "%s–%s" % (pc(c["wilson_lo"]), pc(c["wilson_hi"])), E(", ".join("%s ×%d" % kv for kv in c["selected_anyway"]) or "—")] for c in s["controls"]]))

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
