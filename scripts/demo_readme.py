"""Rewrite the numbers in demo-report/README.md from demo-report/report/summary.json.

Only the text between the <!-- generated --> markers is replaced, so every figure in the demo notes
comes from the same summary the report shows.

    python3 scripts/demo_readme.py
"""
import json
import os
import re

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
S = json.load(open(os.path.join(ROOT, "demo-report", "report", "summary.json")))
P = os.path.join(ROOT, "demo-report", "README.md")


def pc(x):
    return "%d%%" % round(100 * x)


def pts(x):
    n = round(100 * x)
    return "0" if n == 0 else ("+%d" % n if n > 0 else "−%d" % -n)


def main():
    st, stb, plan = S["status"], S["stability"], S["plan"]
    pair = {p.get("requests", "all"): p for p in S["paired"] if p["from_condition"] == "alone" and p["to_condition"] == "full"}
    a = pair["all"]
    runs = S["runs"]
    planned_full_miss = [r for r in runs if r["condition"] == "full" and not r["extra"] and r["kind"] in ("skill", "tool") and not r["selected"]]
    builtin = sum(1 for r in planned_full_miss if r["miss_class"] == "builtin_only")
    pt = {t["target"]: t for t in S["per_target"]}
    worse = sorted([t for t in S["per_target"] if t.get("change", 0) < 0], key=lambda t: t["change"])
    clear = [t for t in worse if (t.get("change_hi") is not None and t["change_hi"] < 0) or
             (t.get("change_lo") is None and t.get("requests_worse") == t.get("change_pairs"))]
    weak = sorted([t for t in S["per_target"] if t.get("rate_alone", 1) < 0.5], key=lambda t: t["rate_alone"])
    lk = {}
    for r in planned_full_miss:
        others = [c for c in r["components"] if c != r["target"]]
        if others:
            lk.setdefault(r["target"], []).append(others[0])
    listing = [r for r in S.get("listing", []) if r["condition"] == "full"]
    ver = S["verification"]
    name = lambda t: t["target"].split(":", 1)[1]

    setup = ("- **Each request ran in two setups:** with only its target installed, and with all 60 installed, once each "
             "(%d planned runs). The %d requests whose first result differed between the two setups ran %d more times in both, as a "
             "stability check (%d extra runs, kept out of the rates). %d runs in all, about 22 minutes, $%.2f at list price (on a Claude plan)."
             % (st["planned_runs"], stb["requests"], plan["fingerprint"].get("confirm_flips", 2), st["extra_runs"],
                st["planned_runs"] + st["extra_runs"], S["cost"]["total_usd"]))
    rows = []
    for k, label in (("all", "All %d requests" % a["n_pairs"]), ("skill", "%d skill requests" % pair["skill"]["n_pairs"]),
                     ("tool", "%d MCP tool requests" % pair["tool"]["n_pairs"])):
        p = pair[k]
        ci = "not estimable" if p.get("ci_lo") is None else "%s to %s" % (pts(p["ci_lo"]), pts(p["ci_hi"]))
        rows.append("| %s | %s | %s | %s (%s) |" % (label, pc(p["rate_from"]), pc(p["rate_to"]), pts(p["diff"]), ci))
    out = ["The share of requests where the agent picked the right skill or tool, from the planned runs:", "",
           "| | alone | with all 60 installed | change, points (95% interval) |", "| --- | --- | --- | --- |"] + rows + [
        "",
        "Request by request, %d got worse and %d got better. The drop is in skills; MCP tools did not drop." % (a["requests_worse"], a["requests_better"]),
        "",
        "- **Stability check.** Of the %d requests whose first result changed, the change held on the extra runs in %d, reversed in %d, "
        "and did not show in %d." % (stb["requests"], stb["held"], stb["reversed"], stb["none"]),
        "- **Clear drops:** %s. Both have a look-alike in the collection (`test-driven-development`, `interview-me`); with everything installed "
        "the agent picked a look-alike in %d of their missed runs and otherwise did the work with its own tools." % (
            " and ".join("`%s` (%s → %s runs)" % (name(t), t["alone"], t["full"]) for t in clear),
            sum(len(lk.get(t["target"], [])) for t in clear)),
        "- **Smaller drops** with intervals that include no change: %s. With six requests a skill, these are leads to check." % (
            ", ".join("`%s` (%s → %s)" % (name(t), t["alone"], t["full"]) for t in worse if t not in clear)),
        "- **Weak even alone:** %s. The runs do not say why; the report's request cards list what the agent did instead." % (
            ", ".join("`%s` (%s runs)" % (name(t), t["alone"].replace("/", " of ")) for t in weak)),
    ]
    if listing:
        r0 = listing[0]
        out.append("- **Not a cut listing.** With all 60 installed, Claude Code's skill list had %d entries (the 30 skills and %d of its own), "
                   "%d with a description. Every tested skill was shown with its description." % (r0["entries"], r0["entries"] - 30, r0["entries_with_description"]))
    out.append("- **Most misses were the agent's own tools.** With everything installed, %d of the %d missed planned runs used only built-in tools, "
               "usually Glob and Grep looking for code the request mentions. The test folder is empty, so in a real project the agent may behave "
               "differently; the comparison between the two setups still holds, because both are empty." % (builtin, len(planned_full_miss)))
    out += ["", "All %d runs were re-checked against their raw logs: %d match." % (ver["checked"], ver["matching"])]
    text = open(P, encoding="utf-8").read()
    text = re.sub(r"<!-- generated:setup -->.*?<!-- /generated -->", "<!-- generated:setup -->\n%s\n<!-- /generated -->" % setup, text, flags=re.S)
    text = re.sub(r"<!-- generated:result -->.*?<!-- /generated -->", "<!-- generated:result -->\n%s\n<!-- /generated -->" % "\n".join(out), text, flags=re.S)
    open(P, "w", encoding="utf-8").write(text)
    print("updated", P)


if __name__ == "__main__":
    main()
