"""Write the report: one self-contained HTML page plus JSON and CSV tables.

Every table in the page is also a CSV, every rate links back to run ids, and every run row links to
its raw log and the line numbers the detection came from.
"""
from __future__ import annotations

import csv
import html
import json
import os
from typing import List, Optional

from .analysis import LABEL, summarize, retain, load_attempts
from .score import MISS_CLASSES
from .runner import scrub_home
from .verify import verify

# Reference categorical palette (dataviz skill), light / dark, fixed order.
SERIES_LIGHT = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
SERIES_DARK = ["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#0ca30c", "#9085e9", "#e66767"]
MISS_LABELS = {"selected": "selected the target", "other_skill": "another skill", "other_tool": "another MCP tool",
               "turn_limit_no_component": "turn limit, no skill/tool", "builtin_only": "built-in tools only",
               "no_tool_call": "no tool call"}
E = html.escape


def pc(x) -> str:
    return "n/a" if x is None or x != x else "%.1f%%" % (100 * x)


def pp(x) -> str:
    return "n/a" if x is None or x != x else "%+.1f\u00a0pp" % (100 * x)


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
            out.append('<g class="hit" data-tip="%s"><line class="ci %s" x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f"/>'
                       '<circle class="dot %s" cx="%.1f" cy="%.1f" r="5"/><rect x="%.1f" y="%d" width="24" height="%d" fill="transparent"/></g>'
                       % (E(tip), cls, x, x, y(r["ci_lo"]), y(r["ci_hi"]), cls, x, y(r["rate"]), x - 12, T, ph))
        lx, ly = pts[-1][0], y(pts[-1][1]["rate"])
        out.append('<text class="lbl" x="%.1f" y="%.1f" dy="4">%s</text>' % (L + pw + 10, ly + 0, E(_short(cfg))))
        out.append('<line class="ln %s" x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f" stroke-dasharray="2 3"/>' % (cls, lx + 8, L + pw + 6, ly, ly))
    out.append("</svg>")
    return "\n".join(out)


def miss_chart(misses: List[dict], sizes: dict) -> str:
    if not misses:
        return ""
    keys = ["selected"] + MISS_CLASSES
    bh, gap, L, W = 18, 8, 230, 720
    H = 30 + len(misses) * (bh + gap)
    pw = W - L - 20
    out = ['<svg class="chart" viewBox="0 0 %d %d" role="img" aria-label="Outcome of each run">' % (W, H)]
    for i, m in enumerate(misses):
        yy = 8 + i * (bh + gap)
        out.append('<text class="axis" x="%d" y="%d" text-anchor="end" dy="13">%s · %s</text>' % (L - 8, yy, E(_short(m["config"])), E(cond_label(m["condition"], sizes))))
        x = L
        for j, k in enumerate(keys):
            v = m.get(k, 0)
            if not v:
                continue
            w = pw * v / m["n"]
            tip = "%s · %s: %s %d of %d (%s)" % (m["config"], cond_label(m["condition"], sizes), MISS_LABELS[k], v, m["n"], pc(v / m["n"]))
            out.append('<rect class="seg f%d" data-tip="%s" x="%.1f" y="%d" width="%.1f" height="%d" rx="2"/>' % (j, E(tip), x, yy, max(0.5, w - 2), bh))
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
@media (max-width:600px){h1{font-size:22px}table{font-size:12px}}
"""

JS = """
const tip=document.getElementById('tip');
document.querySelectorAll('[data-tip]').forEach(el=>{
 el.addEventListener('mousemove',e=>{tip.textContent=el.getAttribute('data-tip');tip.style.display='block';
  const x=Math.min(e.clientX+14,window.innerWidth-tip.offsetWidth-8);tip.style.left=x+'px';tip.style.top=(e.clientY+14)+'px';});
 el.addEventListener('mouseleave',()=>{tip.style.display='none';});
});
"""


def render_html(s: dict, ver: dict) -> str:
    plan = s.get("plan") or {}
    sizes = plan.get("condition_sizes") or {}
    configs, conds = s["counts"]["configs"], s["counts"]["conditions"]
    runs = s["runs"]
    P = []
    P.append("<h1>Skill and tool selection report</h1>")
    P.append('<p class="small">%s · %d retained runs · generated by skillcheck %s</p>' % (
        E(s["run_dir"]), s["counts"]["retained"], E(str(plan.get("skillcheck_version", "?")))))
    P.append('<div class="label"><b>%s</b> A run counts as a selection when the agent invoked the target skill or MCP tool '
             'before the run ended; skill bodies and tool results were stubs, so nothing was actually done.</div>' % E(LABEL))

    # headline sentences
    heads = []
    for cfg in configs:
        pr = [p for p in s["paired"] if p["config"] == cfg and p["from_condition"] == "alone"]
        if pr:
            p = pr[-1]
            ra = next((r for r in s["rates"] if r["config"] == cfg and r["requests"] == "all" and r["condition"] == "alone"), None)
            rb = next((r for r in s["rates"] if r["config"] == cfg and r["requests"] == "all" and r["condition"] == p["to_condition"]), None)
            if ra and rb:
                heads.append("<li><b>%s</b>: %s alone → %s with %s installed (%s, 95%% %s to %s; %d of %d requests worse, %d better).</li>" % (
                    E(cfg), pc(ra["rate"]), pc(rb["rate"]), E(cond_label(p["to_condition"], sizes)), pp(p["diff"]),
                    pp(p["ci_lo"]), pp(p["ci_hi"]), p["requests_worse"], p["n_pairs"], p["requests_better"]))
    if heads:
        P.append("<ul>%s</ul>" % "".join(heads))

    # setup
    P.append("<h2>Setup</h2>")
    rows = []
    for cfg, d in (plan.get("configs") or {}).items():
        resolved = sorted({x.get("model_resolved") for x in s.get("_raw_retained", []) if x["config"] == cfg and x.get("model_resolved")})
        rows.append([E(cfg), E(str(d.get("harness_version") or "not recorded")), E(str(d.get("model_requested") or "default")),
                     E(", ".join(resolved) or "not reported"), E(str(d.get("observation_window", ""))), E(str(d.get("detector", "")))])
    if rows:
        P.append(table(["configuration", "harness version", "model requested", "model reported", "observation window", "detection rule"], rows))
    req = plan.get("requests") or {}
    cat = plan.get("catalog") or {}
    stubs = plan.get("stubs") or {}
    started = sorted(x.get("started") or "" for x in s.get("_raw_retained", []) if x.get("started"))
    meta = [
        ["Conditions", E(", ".join("%s" % cond_label(c, sizes) for c in conds))],
        ["Requests", "%s requests (%s), source <code>%s</code>, sha256 <code>%s</code>" % (
            req.get("n", "?"), E(", ".join("%s %s" % (v, k) for k, v in (req.get("kinds") or {}).items())), E(str(req.get("source"))), E(str(req.get("sha256", "?"))))],
        ["Catalog", "%s skills, %s MCP tools, manifest sha256 <code>%s</code>" % (cat.get("n_skills", "?"), cat.get("n_tools", "?"), E(str(cat.get("sha256", "?"))))],
        ["Repetitions / seed", "%s per request · seed %s (filler order, execution order, bootstrap) · %d bootstrap resamples" % (
            plan.get("reps", "?"), s["seed"], s["bootstrap_resamples"])],
        ["Stubs", ("style <code>%s</code>; skill body sha256 <code>%s…</code>; tool result sha256 <code>%s…</code>" % (
            E(str(stubs.get("style"))), E(str(stubs["skill_body_sha256"])[:16]), E(str(stubs["tool_result_sha256"])[:16])))
         if stubs.get("skill_body_sha256") else "style <code>%s</code> (texts not recorded)" % E(str(stubs.get("style", "not recorded")))],
        ["Runs", "%d attempts, %d retained, %d jobs never completed without an infrastructure failure%s" % (
            s["counts"]["attempts"], s["counts"]["retained"], s["counts"]["jobs_without_valid_attempt"],
            (" · first %s, last %s" % (started[0], started[-1])) if started else "")],
        ["Python / platform", E("%s · %s" % (plan.get("python", "not recorded"), plan.get("platform", "not recorded")))],
    ]
    P.append(table(["", ""], meta))

    # rates
    P.append("<h2>Selection rate by condition</h2>")
    P.append('<p>Each dot is the share of runs that selected the target; bars are 95% intervals (request-cluster bootstrap, or Wilson when every run agrees). Hover for numbers.</p>')
    if len(configs) > 1:
        P.append('<div class="legend">%s</div>' % "".join('<span class="key"><i class="seriesKey" style="background:var(--s%d)"></i>%s</span>' % (i % 8, E(c)) for i, c in enumerate(configs)))
    P.append('<div class="card">%s</div>' % rate_chart(s["rates"], conds, sizes, configs))
    rr = []
    for r in s["rates"]:
        rr.append([nw(E(r["config"])), E(r["requests"]), nw(E(cond_label(r["condition"], sizes))), "%d/%d" % (r["k"], r["n"]), pc(r["rate"]),
                   nw("%s–%s" % (pc(r["ci_lo"]), pc(r["ci_hi"]))), E(short_method(r["ci_method"])), str(r["n_requests"]),
                   "%d/%d" % (r["first_batch_k"], r["n"]), "%d (%d with target)" % (r["turn_limited"], r["turn_limited_with_target"])])
    P.append(table(["configuration", "requests", "condition", "selected", "rate", "95% interval", "method", "requests",
                    "first batch = target", "turn-limited"], rr))
    P.append('<p class="small">bootstrap = request-cluster bootstrap, %d resamples, seed %d (requests resampled, repetitions averaged within a request); '
             'Wilson = Wilson score interval, used when every run agrees. “first batch = target”: the first skill/tool calls the model made, '
             'before any stub content reached it, included the target.</p>' % (s["bootstrap_resamples"], s["seed"]))
    if any(r["target_not_exposed"] for r in s["rates"]):
        P.append('<p class="warn">Some runs had a target skill that the harness did not list as loaded; see the runs table (<code>target_not_exposed</code>).</p>')

    # paired
    if s["paired"]:
        P.append("<h2>Paired change on the same requests</h2>")
        P.append("<p>Difference in selection rate between two conditions, computed request by request, so the same requests are compared.</p>")
        P.append(table(["configuration", "from", "to", "change", "95% interval", "method", "requests worse / better / same"],
                       [[nw(E(p["config"])), nw(E(cond_label(p["from_condition"], sizes))), nw(E(cond_label(p["to_condition"], sizes))), pp(p["diff"]),
                         nw("%s to %s" % (pp(p["ci_lo"]), pp(p["ci_hi"]))), E(short_method(p["ci_method"])),
                         "%d / %d / %d" % (p["requests_worse"], p["requests_better"], p["requests_same"])] for p in s["paired"]]))

    # misses
    P.append("<h2>What happened when the target was not selected</h2>")
    P.append("<p>Every run falls in exactly one class (first match): the target, another skill, another MCP tool, the turn limit with no skill or tool, built-in tools only, or no tool call at all.</p>")
    P.append('<div class="card">%s</div>' % miss_chart(s["misses"], sizes))
    P.append(table(["configuration", "condition", "runs"] + [MISS_LABELS[k] for k in ["selected"] + MISS_CLASSES],
                   [[E(m["config"]), E(cond_label(m["condition"], sizes)), str(m["n"])] + [str(m.get(k, 0)) for k in ["selected"] + MISS_CLASSES]
                    for m in s["misses"]]))

    # at risk
    P.append("<h2>At-risk components</h2>")
    if s["at_risk"]:
        P.append("<p>Targets selected in under half of the runs at the largest condition, or losing 30 points or more from alone. "
                 "“Picked instead” counts what the agent selected in the misses; look-alikes come from the static audit.</p>")
        P.append(table(["configuration", "target", "alone", "largest", "change", "picked instead", "miss classes", "look-alikes", "audit issues"],
                       [[E(a["config"]), "<code>%s</code>" % E(a["target"]), pc(a["alone_rate"]),
                         "%s (%s)" % (pc(a["largest_rate"]), E(cond_label(a["largest_condition"], sizes))), pp(a["largest_rate"] - a["alone_rate"]),
                         E(", ".join("%s ×%d" % (c, n) for c, n in a["picked_instead"]) or "—"),
                         E(", ".join("%s %d" % kv for kv in a["miss_classes"].items())),
                         E(", ".join("%s (%.2f)" % (c, j) for c, j in a["lookalikes"]) or "—"),
                         E("; ".join(a["audit_issues"]) or "—")] for a in s["at_risk"]]))
    else:
        P.append("<p>None by the stated thresholds (or no alone condition to compare with).</p>")

    # per target
    P.append("<h2>Per target</h2>")
    P.append(table(["configuration", "target"] + [cond_label(c, sizes) for c in conds],
                   [[E(t["config"]), "<code>%s</code>" % E(t["target"])] + [E(t.get(c, "—")) for c in conds] for t in s["per_target"]]))

    if s["controls"]:
        P.append("<h2>Controls</h2>")
        P.append("<p><b>negative</b>: requests no installed component should serve; correct = no skill or tool selected. "
                 "<b>explicit</b>: requests that name the component; correct = it was selected.</p>")
        P.append(table(["configuration", "condition", "control", "correct", "rate", "Wilson 95%", "selected anyway"],
                       [[E(c["config"]), E(cond_label(c["condition"], sizes)), E(c["control"]), "%d/%d" % (c["correct"], c["n"]), pc(c["rate"]),
                         "%s–%s" % (pc(c["wilson_lo"]), pc(c["wilson_hi"])), E(", ".join("%s ×%d" % kv for kv in c["selected_anyway"]) or "—")]
                        for c in s["controls"]]))

    if s["lexical_overlap"]:
        P.append("<h2>Requests that share a word with the target's name</h2>")
        P.append("<p>Such requests can be matched by wording alone, which inflates selection. Rates are shown split by that flag.</p>")
        P.append(table(["configuration", "condition", "shares a name word", "selected", "rate"],
                       [[E(o["config"]), E(cond_label(o["condition"], sizes)), "yes" if o["request_shares_name_word"] else "no",
                         "%d/%d" % (o["k"], o["n"]), pc(o["rate"])] for o in s["lexical_overlap"]]))

    P.append("<h2>Observation window and termination</h2>")
    P.append("<p>Runs that hit the turn limit stay in every denominator: a target selected before the limit counts; a run that hit the limit without it is “not observed within the window”, not “never selected”. Infrastructure failures (timeouts, rate limits, harness errors) are retried on resume and excluded from rates.</p>")
    P.append(table(["configuration", "condition", "attempts", "retained", "completed", "turn limit", "infra-failed attempts", "jobs with no valid attempt", "all terminations"],
                   [[E(t["config"]), E(cond_label(t["condition"], sizes)), str(t["attempts"]), str(t["retained"]), str(t["completed"]), str(t["turn_limit"]),
                     str(t["infra_failed_attempts"]), str(t["jobs_without_valid_attempt"]), E(", ".join("%s %d" % kv for kv in t["by_termination"].items()))]
                    for t in s["termination"]]))

    a = s.get("audit")
    if a:
        P.append("<h2>Catalog audit (static)</h2>")
        cb, cx, m = a["harness_budgets"]["claude-code"], a["harness_budgets"]["codex"], a["mcp"]
        items = ["Claude Code skill listing: {:,} chars vs {:,}-char budget → {}".format(cb["listing_chars"], cb["budget_chars"], "fits" if cb["fits"] else "<b>over budget</b>"),
                 "Codex skill listing: ≈{:,} tokens vs {:,}-token budget → {}".format(cx["listing_tokens_est"], cx["budget_tokens"], "fits" if cx["fits"] else "<b>over budget</b>"),
                 "MCP: {} servers, {} tools, ≈{:,} definition tokens".format(m["servers"], m["tools"], m["definition_tokens_est"])]
        if a["skills"].get("issue_counts"):
            items.append("Issues: " + E(", ".join("%s %d" % kv for kv in a["skills"]["issue_counts"].items())))
        P.append("<ul>%s</ul>" % "".join("<li>%s</li>" % x for x in items))
        if a.get("lookalikes"):
            P.append(table(["look-alike pair", "overlap", "shared words"], [["<code>%s</code> ~ <code>%s</code>" % (E(p["a"]), E(p["b"])), "%.2f" % p["jaccard"],
                                                                           E(" ".join(p["shared_words"][:8]))] for p in a["lookalikes"][:12]]))

    c = s["cost"]
    P.append("<h2>Cost</h2>")
    P.append("<p>Total recorded: <b>$%.4f</b>%s. %s</p>" % (c["total_usd"], (" (ledger $%.4f)" % c["ledger_total_usd"]) if c["ledger_total_usd"] is not None else "",
             ("%d attempts reported no cost, so a cap could not see them." % c["attempts_without_cost"]) if c["attempts_without_cost"] else ""))
    P.append(table(["configuration", "condition", "attempts", "total", "mean per run", "basis"],
                   [[E(r["config"]), E(cond_label(r["condition"], sizes)), str(r["attempts"]), "$%.4f" % r["total_usd"],
                     "—" if r["mean_usd"] is None else "$%.4f" % r["mean_usd"], E("; ".join(r["bases"]))] for r in c["rows"]]))

    P.append("<h2>Audit trail</h2>")
    if ver.get("checked"):
        okc = "ok" if not ver["mismatches"] and not ver.get("raw_hash_mismatch") else "warn"
        P.append('<p class="%s">Re-parsed %d raw logs with the current detectors: %d match the recorded detection and score; %d mismatch; %d raw logs changed since recording.</p>'
                 % (okc, ver["checked"], ver["matching"], len(ver["mismatches"]), len(ver.get("raw_hash_mismatch") or [])))
        if ver["mismatches"]:
            P.append(table(["attempt", "problems"], [[E(x["attempt_id"]), E("; ".join(x["problems"]))] for x in ver["mismatches"][:50]]))
    else:
        P.append("<p>%s</p>" % E(ver.get("note", "No raw logs to re-check.")))

    P.append("<h2>Method and limits</h2><ul>%s</ul>" % "".join("<li>%s</li>" % x for x in [
        "<b>Selection, not quality.</b> Skill bodies were replaced by a one-line stub and MCP tools answered with a stub result; nothing was executed and answers were not graded.",
        "<b>Detection rules differ by harness.</b> Claude Code: a <code>Skill</code> tool call (an invocation attempt). Codex: a shell command that reads <code>skills/&lt;name&gt;/SKILL.md</code> (a proxy; reading several counts each). Custom agents: their recorded tool calls.",
        "<b>Observation windows differ by harness</b> (turn cap vs. timeout) and are listed in Setup; compare configurations with that in mind. Differences are between configurations, not models.",
        "<b>First batch = target</b> is decided before any stub content reaches the model; the main rate also counts later selections within the window.",
        "<b>Intervals</b> describe variation over these requests; they do not cover other requests, other catalogs or other filler samples.",
        "<b>Minimal context.</b> Runs happen in an empty folder; requests that mention files refer to files that do not exist.",
    ]))

    # runs appendix
    P.append("<h2>Every run</h2><details><summary>Show %d retained runs (with raw log links and evidence lines)</summary>" % len(runs))
    rr = []
    for r in sorted(runs, key=lambda x: (x["config"], x["condition"], x["request_id"], x["rep"])):
        raw = r.get("raw_log")
        link = ('<a href="../%s">%s</a>%s' % (E(raw), E(os.path.basename(raw)), (" lines " + ", ".join(map(str, r["evidence_lines"]))) if r["evidence_lines"] else "")) if raw else "—"
        rr.append([E(r["config"]), E(cond_label(r["condition"], sizes)), E(r["request_id"]), E(r["kind"]),
                   "yes" if r["selected"] else ("correct" if r.get("correct_negative") else "no"),
                   "yes" if r["first_batch_target"] else "no", E(str(r["miss_class"] or "—")), E(r["termination"]),
                   E(", ".join(r["components"]) or "—"), E(", ".join(r["builtins"]) or "—"), link])
    P.append(table(["configuration", "condition", "request", "kind", "selected", "first batch", "miss class", "termination", "skills/tools", "built-ins", "raw log"], rr))
    P.append("</details>")
    P.append('<p class="small">Tables are also in this folder as CSV (rates, paired, misses, per_target, at_risk, controls, termination, cost, runs) and in summary.json.</p>')
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>Selection report</title><style>%s</style></head><body><main>%s</main><div id="tip"></div><script>%s</script></body></html>'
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
    html_text = render_html(s, ver)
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
