#!/usr/bin/env python3
"""Turn the closet-full-of-skills study's MCP-tool runs into a Fitting Room run folder, re-scoring
every run from its raw log.

    python3 scripts/import_closet_mcp.py <closet-full-of-skills dir> haiku <out dir>

Source: Experiment 2 of the study's published tool runs (round 3: Claude Code 2.1.328, --max-turns 8,
MCP calls allowed, the stub server answering "Done.", one fresh folder per run, each run ended at the
first accepted call): `mcp/<model>_round3.jsonl` plus one gzipped raw log per run in `mcp/raw_r3/`.
A run ended at the accepted call has no `result` event; it is counted as completed, as in the study.

What is taken from the study and what is recomputed:
  - request text, target and accepted alternatives: from the study's records (frozen here);
  - the installed set of each run: read from the `system/init` event of its own raw log
    (the MCP tools Claude Code listed), saved in installed_sets.json;
  - everything else (calls, selection, first batch, miss class, termination, cost) is recomputed
    by Fitting Room's Claude Code parser from the raw log. Agreement with the study's own
    `hit_strict` is recorded in plan.json.

Each raw log is rewritten into Fitting Room's raw format (header line, the agent's stdout as it was,
footer line) and stored gzip-compressed, so `fittingroom report` re-verifies every run.
"""
import gzip
import hashlib
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "src"))
from fittingroom.adapters import build_index  # noqa: E402
from fittingroom.adapters.base import TERMINATIONS_INFRA, finalize_termination, read_raw, redact  # noqa: E402
from fittingroom.adapters.claude_code import parse_stream  # noqa: E402
from fittingroom.audit import run_audit  # noqa: E402
from fittingroom.catalog import Catalog, canonical_json, load_tools, normalize_component, sha256_text  # noqa: E402
from fittingroom import __version__  # noqa: E402
from fittingroom.requests import freeze, normalize_rows  # noqa: E402
from fittingroom.runner import RUN_SCHEMA, file_sha256, scrub_home, slug  # noqa: E402
from fittingroom.score import score  # noqa: E402

COND = {"mcp_alone": "alone", "mcp_pack20": "n20", "mcp_crowd200": "n220", "mcp_crowdall": "full"}
ORDER = ["alone", "n20", "n220", "full"]
TURNS = 8
HARNESS = "2.1.328"


def write_gz(path, text):
    """Deterministic gzip (no timestamp or file name in the header), so re-imports give identical bytes."""
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0) as gz:
        gz.write(text.encode("utf-8"))
    with open(path, "wb") as fh:
        fh.write(buf.getvalue())


def main(src, model, out):
    os.makedirs(os.path.join(out, "raw"), exist_ok=True)
    res_name = "%s_round3.jsonl" % model
    res_path = os.path.join(src, "mcp", res_name)
    res_sha = hashlib.sha256(open(res_path, "rb").read()).hexdigest()
    records = [(ln, json.loads(line)) for ln, line in enumerate(open(res_path, encoding="utf-8"), 1)]
    records = [(ln, r) for ln, r in records if r["env"].split("/")[0] in COND]

    tools = load_tools(os.path.join(src, "mcp", "tools_inventory.json"))
    catalog = Catalog([], tools)
    index = build_index(catalog)
    mcp_map = index.get("claude_mcp", {})

    # requests, frozen (ids keep the study's prompt index)
    seen, rows = set(), []
    for _, r in sorted(records, key=lambda x: (x[1]["target"], x[1]["i"])):
        rid = "tool:%s#%d" % (r["target"], r["i"])
        if rid in seen:
            continue
        seen.add(rid)
        rows.append({"id": rid, "target": r["target"], "text": r["prompt"], "accept": r["accept"], "kind": "tool",
                     "origin": "closet-full-of-skills/mcp/mcp_targets.json"})
    reqs = normalize_rows(rows)
    doc = freeze(reqs, source="closet-full-of-skills/mcp/mcp_targets.json", catalog=catalog,
                 note="imported from the published study (Experiment 2, round 3)")
    doc["frozen_at"] = "2026-11-27T00:00:00+00:00"
    json.dump(doc, open(os.path.join(out, "requests.frozen.json"), "w"), indent=1)
    by_id = {q["id"]: q for q in reqs}

    cfg = "claude-code/%s/t%d" % (model, TURNS)
    installed_sets, sizes = {}, {}
    agree = disagree = 0
    disagreements = []
    n = 0
    with open(os.path.join(out, "runs.jsonl"), "w", encoding="utf-8") as fh:
        for ln, r in records:
            cond = COND[r["env"].split("/")[0]]
            rid = "tool:%s#%d" % (r["target"], r["i"])
            req = by_id[rid]
            study_raw = os.path.join(src, "mcp", r["raw"])
            d = json.load(gzip.open(study_raw, "rt", encoding="utf-8"))
            attempt_id = "%s__%s__%s__r0__a1" % (slug(cfg), cond, slug(rid))
            header = {"fittingroom_raw": 1, "cmd": d["cmd"], "cwd": None, "env_overrides": {}, "stdin_chars": None,
                      "attempt_id": attempt_id, "condition": cond, "request_id": rid,
                      "imported_from": {"file": "mcp/" + r["raw"], "results_line": ln}}
            stderr = d.get("stderr") or ""
            footer = {"fittingroom_raw_footer": 1, "returncode": d.get("returncode"), "timed_out": False,
                      "duration_s": None, "stderr_tail": stderr[-2000:]}
            if r.get("sub") == "stopped_on_hit":
                footer["stopped_on_hit"] = True
            body = d["stdout_events"]
            text = json.dumps(header) + "\n" + body + ("" if body.endswith("\n") else "\n") + json.dumps(footer) + "\n"
            text, _ = redact(text)
            text = json.dumps(scrub_home(json.loads(text.split("\n", 1)[0]))) + "\n" + text.split("\n", 1)[1]
            raw_rel = os.path.join("raw", attempt_id + ".jsonl.gz")
            write_gz(os.path.join(out, raw_rel), text)

            lines = read_raw(os.path.join(out, raw_rel))
            trace = finalize_termination(parse_stream(lines, index), footer)
            listed = (trace.exposed or {}).get("tools") or []
            installed = sorted({normalize_component(mcp_map[t]) for t in listed if t in mcp_map})
            unknown = [t for t in listed if t.startswith("mcp__") and t not in mcp_map]
            if unknown:
                raise SystemExit("%s: MCP tools not in the inventory: %s" % (study_raw, unknown[:5]))
            key = sha256_text(canonical_json(installed))
            installed_sets[key] = installed
            sizes.setdefault(cond, set()).add(len(installed))
            sc = score(trace, req, installed)
            if bool(sc["selected"]) == bool(r["hit_strict"]):
                agree += 1
            else:
                disagree += 1
                disagreements.append({"attempt_id": attempt_id, "fittingroom": sc["selected"], "study_hit_strict": r["hit_strict"]})
            rec = {"schema": RUN_SCHEMA, "attempt_id": attempt_id, "config": cfg, "adapter": "claude-code",
                   "condition": cond, "request_id": rid, "rep": 0, "attempt": 1,
                   "kind": "tool", "target": req["target"], "accept": req["accept"], "lexical_overlap": req["lexical_overlap"],
                   "n_installed": {"skills": 0, "tools": len(installed)}, "condition_sha256": key,
                   "raw_log": raw_rel, "raw_sha256": file_sha256(os.path.join(out, raw_rel)),
                   "started": None, "duration_s": None,
                   "termination": trace.termination, "infra_fail": trace.termination in TERMINATIONS_INFRA, "error": trace.error,
                   "turn_cap": TURNS, "model_requested": model, "model_resolved": trace.model_resolved,
                   "harness_version": trace.harness_version, "calls": [c.__dict__ for c in trace.calls], "server_calls": [],
                   "exposure": {"reported": bool(trace.exposed), "tools_listed": len(listed), "mcp_tools_listed": len(installed),
                                "mcp_failed": [m["name"] for m in (trace.exposed or {}).get("mcp_servers") or []
                                               if m.get("status") not in ("connected", None)]},
                   "score": sc, "usage": trace.usage, "cost_usd": trace.cost_usd, "cost_basis": trace.cost_basis,
                   "info": trace.info, "source": {"file": "mcp/" + res_name, "line": ln, "sha256": res_sha}}
            fh.write(json.dumps(rec) + "\n")
            n += 1

    json.dump(installed_sets, open(os.path.join(out, "installed_sets.json"), "w"))
    with open(os.path.join(out, "catalog.json"), "w", encoding="utf-8") as fh:
        json.dump(catalog.to_job_dict(), fh)
    with open(os.path.join(out, "catalog_manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(catalog.manifest(), fh, indent=1)
    with open(os.path.join(out, "audit.json"), "w", encoding="utf-8") as fh:
        json.dump(scrub_home(run_audit(catalog)), fh, indent=1)
    cond_sizes = {c: (min(sizes[c]) if len(sizes[c]) == 1 else "%d-%d" % (min(sizes[c]), max(sizes[c]))) for c in ORDER if c in sizes}
    plan = {"schema": "fittingroom.plan/1", "created": "2026-11-27", "fittingroom_version": __version__, "seed": 20261120,
            "conditions": [c for c in ORDER if c in sizes], "condition_sizes": cond_sizes, "reps": 1,
            "stubs": {"style": "closet-study", "note": "the study's stub server answering \"Done.\"; MCP calls allowed with --allowedTools"},
            "requests": {"path": "requests.frozen.json", "sha256": doc["sha256"], "n": doc["n_requests"],
                         "source": doc["source"], "kinds": {"tool": doc["n_requests"]}},
            "catalog": {"sha256": catalog.manifest()["sha256"], "n_skills": 0, "n_tools": len(tools),
                        "source": "closet-full-of-skills/mcp/tools_inventory.json"},
            "configs": {cfg: {"adapter": "claude-code", "model_requested": model, "harness_version": HARNESS, "turn_cap": TURNS,
                              "observation_window": "--max-turns %d" % TURNS,
                              "detector": "Fitting Room claude-code parser, re-run on the study's raw logs"}},
            "n_jobs": n,
            "imported_from": {"file": "mcp/" + res_name, "sha256": res_sha, "records": n,
                              "installed_set": "MCP tools listed in each run's system/init event",
                              "agreement_with_study_hit_strict": {"agree": agree, "disagree": disagree, "examples": disagreements[:20]}},
            "selection_label": "selection within the observation window, not answer quality"}
    json.dump(plan, open(os.path.join(out, "plan.json"), "w"), indent=1)
    print("imported %d runs -> %s (agreement with the study's strict hit: %d/%d)" % (n, out, agree, agree + disagree))
    print("condition sizes:", cond_sizes)


if __name__ == "__main__":
    main(*sys.argv[1:4])
