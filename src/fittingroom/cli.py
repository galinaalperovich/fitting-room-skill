"""Command line: fittingroom audit | requests | run | report | mcp-snapshot"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import __version__
from .audit import format_audit, run_audit
from .catalog import Catalog, load_mcp_config


def _default_skill_roots():
    return [p for p in (".claude/skills", ".agents/skills") if os.path.isdir(p)]


def _catalog(a) -> Catalog:
    roots = list(a.skills or [])
    if getattr(a, "installed", None):
        from .catalog import installed_skill_roots
        found = installed_skill_roots(a.installed)
        print("skills found in: %s" % (", ".join(found) or "(nothing installed)"), file=sys.stderr)
        roots += found
    if not roots:
        roots = _default_skill_roots()
    return Catalog.load(roots, a.mcp_tools or [])


def add_catalog_args(p):
    p.add_argument("--skills", nargs="*", default=None, metavar="DIR",
                   help="folders searched for SKILL.md (default: ./.claude/skills and ./.agents/skills if present)")
    p.add_argument("--installed", choices=["claude-code", "codex", "all"],
                   help="use the skills you have installed: this project's, your personal ones and, for Claude Code, your plugins'")
    p.add_argument("--mcp-tools", nargs="*", default=None, metavar="FILE",
                   help="MCP tool definitions: JSON {server: [ {name, description, inputSchema} ]}")


# --------------------------------------------------------------------------- audit
def cmd_audit(a):
    cat = _catalog(a)
    cfg_path = a.mcp_config or (".mcp.json" if os.path.exists(".mcp.json") else None)
    cfg = load_mcp_config(cfg_path) if cfg_path else None
    res = run_audit(cat, cfg, a.claude_context_window, a.codex_context_window, a.lookalike_threshold)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(res, fh, indent=1)
    if not a.quiet:
        print(format_audit(res))
        if a.json:
            print("\nfull audit: %s" % a.json)
    return 0


# --------------------------------------------------------------------------- requests
def cmd_requests(a):
    from . import requests as rq
    if a.req_cmd == "freeze":
        rows = rq.normalize_rows(rq._rows_from_file(a.input))
        cat = _catalog(a) if (a.skills or a.mcp_tools or getattr(a, "installed", None)) else None
        doc = rq.freeze(rows, source=os.path.basename(a.input), catalog=cat, note=a.note or "")
        out = a.out or os.path.splitext(a.input)[0] + ".frozen.json"
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1, ensure_ascii=False)
        ov = sum(1 for r in rows if r["lexical_overlap"])
        print("froze %d requests -> %s\nsha256 %s" % (len(rows), out, doc["sha256"]))
        if ov:
            print("%d requests share a word with their target's name (flagged; reported separately)" % ov)
        if doc.get("targets_not_in_catalog"):
            targets = {r["target"] for r in rows if r.get("target")}
            miss_t = [x for x in doc["targets_not_in_catalog"] if x in targets]
            miss_a = [x for x in doc["targets_not_in_catalog"] if x not in targets]
            if miss_t:
                print("WARNING: these targets are not in the collection, so their requests will be skipped: %s" % ", ".join(miss_t))
            if miss_a:
                print("%d alternatives listed under `accept` are not installed (fine: they only count if present)" % len(miss_a))
        return 0
    if a.req_cmd == "generate":
        cat = _catalog(a)
        if a.method == "template":
            res = rq.generate_template(cat, a.per_target, include_tools=not a.skills_only)
        else:
            print("Generating with Claude Code (%s): one model call per component on your Claude account." % a.model)
            res = rq.generate_with_claude(cat, a.per_target, model=a.model)
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump({"requests": res["kept"], "removed_by_name_word_filter": res["removed"],
                       "errors": res.get("errors", [])}, fh, indent=1, ensure_ascii=False)
        print("kept %d, removed %d (shared a word with the target's name) -> %s" % (len(res["kept"]), len(res["removed"]), a.out))
        print("Review and edit them, then: fittingroom requests freeze %s" % a.out)
        return 0
    if a.req_cmd == "check":
        doc = rq.load_frozen(a.input)
        print("ok: %d requests, sha256 %s" % (doc["n_requests"], doc["sha256"]))
        return 0
    return 2


# --------------------------------------------------------------------------- run
def _adapters(a):
    from .adapters import ClaudeCodeAdapter, CodexAdapter, CustomAdapter, MockAdapter
    models = [m.strip() for m in (a.model or "").split(",") if m.strip()] or [None]
    opts = dict(kv.split("=", 1) for kv in (a.agent_option or []))
    out = []
    for m in models:
        if a.adapter == "claude-code":
            out.append(ClaudeCodeAdapter(model=m, max_turns=a.max_turns, disallowed_tools=a.disallowed_tools, timeout=a.timeout,
                                         listing_budget_chars=getattr(a, "listing_budget", None),
                                         clean_env=not getattr(a, "inherit_env", False), effort=getattr(a, "claude_effort", None),
                                         turns_by_kind={"skill": 3, "tool": 8} if getattr(a, "preset", None) == "closet-study" else None))
        elif a.adapter == "codex":
            out.append(CodexAdapter(model=m, effort=a.effort, codex_home=a.codex_home, timeout=a.timeout,
                                    web_search=getattr(a, "codex_web_search", False), skill_tokens=getattr(a, "listing_budget", None),
                                    bundled_skills=getattr(a, "preset", None) == "closet-study"))
        elif a.adapter == "custom":
            if not a.agent:
                raise SystemExit("--adapter custom needs --agent path/to/file.py:function")
            out.append(CustomAdapter(agent=a.agent, python=a.agent_python, max_steps=a.max_turns, model=m, timeout=a.timeout,
                                     options=opts, label=a.label, paid=a.allow_paid, seed=a.seed))
        elif a.adapter == "mock":
            out.append(MockAdapter(max_steps=a.max_turns, timeout=a.timeout, options=opts))
    return out


def cmd_run(a):
    from .cost import load_prices
    from .requests import load_frozen
    from .runner import Runner, parse_conditions
    cat = _catalog(a)
    if not cat.ids:
        raise SystemExit("empty catalog: pass --skills and/or --mcp-tools")
    doc = load_frozen(a.requests)
    est = tuple(float(x) for x in a.est_cost_per_run.split(",")) if a.est_cost_per_run else None
    if est and len(est) == 1:
        est = (est[0], est[0])
    cfg = load_mcp_config(a.mcp_config) if a.mcp_config else None
    audit = run_audit(cat, cfg)
    if a.preset == "closet-study":
        a.stub_style = "closet-study"
    adapters = _adapters(a)
    if a.adapter == "claude-code":
        from .adapters.base import session_markers
        inside = session_markers()
        if inside and getattr(a, "inherit_env", False):
            print("WARNING: started from inside a Claude session (%s) with --inherit-env. Each run will inherit that session's "
                  "extra built-in skills and tools, some of them signed in as you. Results will not match a run started from "
                  "a plain terminal. Drop --inherit-env unless you know you need it." % ", ".join(inside), file=sys.stderr)
        elif inside:
            print("note: started from inside a Claude session; runs get a plain-terminal environment, not this session's.", file=sys.stderr)
    if a.max_spend_usd is None:
        paid = [x.config_id() for x in adapters if x.paid]
        if paid and not a.dry_run:
            raise SystemExit("%s is billed per token: pass --allow-paid and an explicit --max-spend-usd." % ", ".join(paid))
        a.max_spend_usd = 10.0
    r = Runner(a.out, cat, doc, a.requests, adapters, parse_conditions(a.conditions), reps=a.reps, seed=a.seed,
               stub_style=a.stub_style, parallel=a.parallel, max_spend_usd=a.max_spend_usd, allow_paid=a.allow_paid,
               est_override=est, stop_on_rate_limit=not a.no_stop_on_rate_limit, keep_workspaces=a.keep_workspaces,
               limit=a.limit, prices=load_prices(a.prices), audit=audit, capture_listing=not a.no_listing_capture,
               confirm=a.confirm_flips, log=lambda *x: print(*x, flush=True))
    e = r.estimate()
    print("Plan: %d runs over %s; seed %d; requests sha256 %s" % (e["runs"], ", ".join(r.conditions), a.seed, doc["sha256"][:12]))
    for row in e["rows"]:
        print("  %-28s %-6s %6s installed  %5d runs  %s" % (row["config"], row["condition"], row["installed"], row["runs"],
              ("$%.3f-$%.3f per run, $%.2f-$%.2f total" % (row["usd_per_run"][0], row["usd_per_run"][1], row["usd_total"][0], row["usd_total"][1]))
              if row["usd_per_run"] else "cost unknown"))
    if a.confirm_flips:
        nreq = len({j["request_id"] for j in r.jobs()[0] if j["condition"] == "alone"})
        extra_rows = [row for row in e["rows"] if row["condition"] == "alone" or row["condition"] == r.conditions[-1]]
        per = [row["usd_per_run"][1] for row in extra_rows if row["usd_per_run"]]
        print("  stability check: %d extra runs in both setups for each request whose first result differs between them;\n"
              "  they are reported apart and never change the main numbers. Not in the estimate above: usually a few requests,\n"
              "  at most %d runs%s if every request changed." % (a.confirm_flips, 2 * a.confirm_flips * nreq * len(adapters),
                                                               (" (up to $%.2f)" % (max(per) * 2 * a.confirm_flips * nreq * len(adapters))) if per else ""))
    if e["usd_total"]:
        print("Estimated total: $%.2f-$%.2f (basis: %s)" % (e["usd_total"][0], e["usd_total"][1], e["rows"][0]["basis"] if e["rows"] else ""))
    if a.max_spend_usd is not None and e["usd_total"] and e["usd_total"][1] > a.max_spend_usd:
        print("Note: the high estimate exceeds the budget ($%.2f); no new run starts once the next one's estimate would not fit." % a.max_spend_usd)
    if a.max_spend_usd is not None and e["paid_configs"]:
        print("The budget decides when to stop starting runs. A run can cost more than estimated, so the total can end a little above it\n"
              "(at most what the %d runs in flight cost beyond their estimates). For a hard limit, set one with your provider." % a.parallel)
    if e["skipped_requests"]:
        print("Skipped requests (target not in catalog): %s" % ", ".join(s["request_id"] for s in e["skipped_requests"][:10]))
    print("Example command: %s" % " ".join(json.dumps(c) if " " in c else c for c in (e["example_command"] or [])))
    for x in adapters:
        if x.name == "claude-code" and not x.isolate:
            print("Note: Claude Code keeps one record of how often each skill is used, shared by all your projects, and uses it to\n"
                  "decide which descriptions to keep when the listing is too long. Picks made in this test add to your record.\n"
                  "To keep it out, set CLAUDE_CODE_OAUTH_TOKEN (from `claude setup-token`); or undo later with\n"
                  "`fittingroom usage restore %s`." % a.out)
            break
    if a.dry_run:
        print("Dry run: nothing executed.")
        return 0
    res = r.run()
    print("Next: fittingroom report %s" % a.out)
    return 0 if not res.get("stopped") or res.get("remaining", 0) == 0 else 3


# --------------------------------------------------------------------------- report / snapshot
def cmd_report(a):
    from .report import write_report
    res = write_report(a.run_dir, a.out, a.seed, a.resamples)
    v = res["verification"]
    print("report: %s/index.html (%d retained runs)" % (res["out_dir"], res["retained"]))
    if v.get("checked"):
        print("raw logs re-parsed: %d, matching %d, mismatches %d" % (v["checked"], v["matching"], len(v["mismatches"])))
    return 0


def cmd_status(a):
    """How far a run folder has got, without computing the report: planned runs done, extra runs, last activity."""
    import time as _t
    from .analysis import expected_jobs, load_attempts, retain, _load_json
    plan = _load_json(os.path.join(a.run_dir, "plan.json"))
    if not plan or not os.path.exists(os.path.join(a.run_dir, "runs.jsonl")):
        print("%s: no runs yet" % a.run_dir)
        return 1
    attempts = load_attempts(a.run_dir)
    kept, failed = retain(attempts)
    reps = int(plan.get("reps") or 1)
    exp = expected_jobs(plan, a.run_dir)
    done = {(r["config"], r["condition"], r["request_id"], r["rep"]) for r in kept if r["rep"] < reps}
    extra = sum(1 for r in kept if r["rep"] >= reps)
    age = _t.time() - os.path.getmtime(os.path.join(a.run_dir, "runs.jsonl"))
    state = "planned runs complete" if exp and exp <= done else "in progress or stopped"
    print("%s: %d of %d planned runs done, %d extra runs, %d jobs failed every attempt; last run recorded %ds ago (%s)."
          % (a.run_dir, len(exp & done), len(exp), extra, len(failed), age, state))
    if exp and exp <= done:
        print("Next: fittingroom report %s" % a.run_dir)
    return 0


def cmd_listing(a):
    """Free: what the harness would show its model for this collection. No model is called."""
    from .adapters import ClaudeCodeAdapter, CodexAdapter
    from .listing import capture_collection
    cat = _catalog(a)
    if not cat.skills:
        raise SystemExit("no skills found: pass --skills DIR or --installed claude-code|codex")
    if a.adapter == "claude-code":
        ad = ClaudeCodeAdapter(model=a.model, listing_budget_chars=a.listing_budget)
    else:
        ad = CodexAdapter(model=a.model, codex_home=a.codex_home or "default", skill_tokens=a.listing_budget)
    res = capture_collection(ad, cat)
    if res is None:
        raise SystemExit("the harness sent no request to the stand-in server; is `%s` installed?" % ad.bin)
    c = res["counts"]
    print("%s listing for %d installed skills: %d entries (%d of the harness's own), about %s characters"
          % (a.adapter, res["installed"], res["entries"], res["harness_own_entries"], "{:,}".format(res["listing_chars"])))
    for k in ("described", "description cut", "name only", "not listed"):
        names = sorted(n for n, v in res["skills"].items() if v["status"] == k)
        if names:
            more = "" if k == "described" or len(names) <= 25 else " ... and %d more" % (len(names) - 25)
            print("  %-16s %4d%s" % (k, c.get(k, 0), "" if k == "described" else "  " + ", ".join(names[:25]) + more))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(res, fh, indent=1)
        print("full listing check: %s" % a.json)
    return 0


def cmd_usage(a):
    from .runner import restore_usage
    print(restore_usage(a.run_dir, dry_run=not a.yes))
    return 0


def cmd_snapshot(a):
    from .mcp_snapshot import snapshot
    if not a.yes_run_servers:
        raise SystemExit("mcp-snapshot starts every stdio server in the config (it runs their code). "
                         "Add --yes-run-servers if that is what you want.")
    res = snapshot(load_mcp_config(a.config), a.timeout)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(res["tools"], fh, indent=1)
    print("saved %d servers, %d tools -> %s" % (len(res["tools"]), sum(len(v) for v in res["tools"].values()), a.out))
    if res["skipped_non_stdio"]:
        print("skipped (not stdio): %s" % ", ".join(res["skipped_non_stdio"]))
    if res["failed"]:
        print("failed: %s" % json.dumps(res["failed"]))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="fittingroom", description="How often does an agent select the right skill or tool, "
                                 "and how does that change as more are installed? (selection within the observation window, not answer quality)")
    ap.add_argument("--version", action="version", version="fittingroom " + __version__)
    sp = ap.add_subparsers(dest="cmd", required=True)

    p = sp.add_parser("audit", help="static audit of skills and MCP tool definitions (free, no model calls)")
    add_catalog_args(p)
    p.add_argument("--mcp-config", help="Claude-style MCP config (default: ./.mcp.json if present)")
    p.add_argument("--claude-context-window", type=int, default=None, help="tokens (default 200,000)")
    p.add_argument("--codex-context-window", type=int, default=None, help="tokens (default 272,000)")
    p.add_argument("--lookalike-threshold", type=float, default=0.5)
    p.add_argument("--json", help="write the full audit as JSON")
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(fn=cmd_audit)

    p = sp.add_parser("requests", help="generate, freeze and check request sets")
    rs = p.add_subparsers(dest="req_cmd", required=True)
    f = rs.add_parser("freeze", help="normalise a request file and freeze it with its sha256")
    f.add_argument("input")
    f.add_argument("--out")
    f.add_argument("--note")
    add_catalog_args(f)
    g = rs.add_parser("generate", help="draft requests from descriptions (review before freezing)")
    add_catalog_args(g)
    g.add_argument("--method", choices=["template", "claude"], default="template")
    g.add_argument("--per-target", type=int, default=6)
    g.add_argument("--model", default="haiku", help="for --method claude")
    g.add_argument("--skills-only", action="store_true")
    g.add_argument("--out", required=True)
    c = rs.add_parser("check", help="verify a frozen file's hash")
    c.add_argument("input")
    p.set_defaults(fn=cmd_requests)

    p = sp.add_parser("run", help="run the requests under each condition")
    add_catalog_args(p)
    p.add_argument("--mcp-config", help="only used for the audit saved with the run")
    p.add_argument("--requests", required=True, help="frozen request file")
    p.add_argument("--adapter", required=True, choices=["claude-code", "codex", "custom", "mock"])
    p.add_argument("--model", help="model id(s), comma-separated for several configurations")
    p.add_argument("--conditions", default="alone,full", help="alone, full, none and/or sizes like 20,200 (default alone,full)")
    p.add_argument("--reps", type=int, default=1)
    p.add_argument("--max-turns", type=int, default=8, help="Claude Code --max-turns / custom max_steps (default 8)")
    p.add_argument("--listing-budget", type=int, help="raise the skill listing budget: characters for Claude Code "
                   "(SLASH_COMMAND_TOOL_CHAR_BUDGET), tokens for Codex (skills.max_context_tokens, at most 10,000)")
    p.add_argument("--codex-web-search", action="store_true", help="leave Codex's built-in web search on (default: off)")
    p.add_argument("--confirm-flips", type=int, default=2, metavar="N",
                   help="stability check: run a request N more times in both setups when its first run came out differently "
                        "alone and with more installed. Reported apart; never part of the rates (default 2; 0 turns it off)")
    p.add_argument("--no-listing-capture", action="store_true", help="skip the free check of what the harness shows its model")
    p.add_argument("--preset", choices=["closet-study"], help="the settings of the study behind the tool: its stand-in texts, "
                   "3 turns for skill requests and 8 for tool requests, Codex's bundled skills left on")
    p.add_argument("--disallowed-tools", default="Bash", help="Claude Code --disallowedTools (default Bash)")
    p.add_argument("--claude-effort", metavar="LEVEL", help="Claude Code --effort (default: the harness default, medium for current models)")
    p.add_argument("--inherit-env", action="store_true",
                   help="Claude Code: start runs with your whole environment instead of a plain-terminal one. Only for a setup "
                        "that needs a variable fittingroom does not pass on; never when started from a Claude session")
    p.add_argument("--timeout", type=int, default=300, help="seconds per run")
    p.add_argument("--codex-home", help="scratch CODEX_HOME logged in with an API key (required for codex)")
    p.add_argument("--effort", default="medium", help="Codex model_reasoning_effort")
    p.add_argument("--agent", help="custom agent: path/to/file.py:function or module:function")
    p.add_argument("--agent-python", help="interpreter for the custom agent (default: this one)")
    p.add_argument("--agent-option", action="append", metavar="KEY=VALUE", help="passed to the agent as ctx.options")
    p.add_argument("--label", help="short name for the custom agent configuration")
    p.add_argument("--seed", type=int, default=20261120)
    p.add_argument("--stub-style", choices=["neutral", "terminal", "closet-study"], default="neutral",
                   help="neutral (default) does not tell the agent to stop; terminal reproduces the study's stub")
    p.add_argument("--parallel", type=int, default=4)
    p.add_argument("--max-spend-usd", type=float, default=None,
                   help="spend budget: no run starts unless its estimate fits; runs in flight can end slightly above it. "
                        "Default $10, and required explicitly for paid adapters")
    p.add_argument("--allow-paid", action="store_true", help="required for per-token-billed adapters (Codex, paid custom agents)")
    p.add_argument("--est-cost-per-run", help="LOW,HIGH USD per run when no measurement exists")
    p.add_argument("--prices", help="JSON price table, USD per 1M tokens")
    p.add_argument("--limit", type=int, help="run at most N new attempts now (resume later)")
    p.add_argument("--no-stop-on-rate-limit", action="store_true")
    p.add_argument("--keep-workspaces", action="store_true")
    p.add_argument("--dry-run", action="store_true", help="print the plan, cost estimate and an example command; run nothing")
    p.add_argument("--out", required=True, help="run folder (re-use it to resume)")
    p.set_defaults(fn=cmd_run)

    p = sp.add_parser("report", help="HTML + JSON + CSV report for a run folder")
    p.add_argument("run_dir")
    p.add_argument("--out")
    p.add_argument("--seed", type=int)
    p.add_argument("--resamples", type=int)
    p.set_defaults(fn=cmd_report)

    p = sp.add_parser("status", help="how far a run folder has got (free, quick)")
    p.add_argument("run_dir")
    p.set_defaults(fn=cmd_status)

    p = sp.add_parser("listing", help="what the harness shows its model for your skills (free, no model calls)")
    add_catalog_args(p)
    p.add_argument("--adapter", default="claude-code", choices=["claude-code", "codex"])
    p.add_argument("--model")
    p.add_argument("--codex-home")
    p.add_argument("--listing-budget", type=int, help="try a raised budget: characters (Claude Code) or tokens (Codex)")
    p.add_argument("--json", help="write the full result as JSON")
    p.set_defaults(fn=cmd_listing)

    p = sp.add_parser("usage", help="Claude Code's skill usage record")
    us = p.add_subparsers(dest="usage_cmd", required=True)
    u = us.add_parser("restore", help="put the counts for the tested skills back to what they were before a run")
    u.add_argument("run_dir")
    u.add_argument("--yes", action="store_true", help="write the change (default: only show it). Close Claude Code first")
    p.set_defaults(fn=cmd_usage)

    p = sp.add_parser("mcp-snapshot", help="start stdio MCP servers and save their tool definitions (runs their code)")
    p.add_argument("--config", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--timeout", type=float, default=20.0)
    p.add_argument("--yes-run-servers", action="store_true")
    p.set_defaults(fn=cmd_snapshot)
    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
