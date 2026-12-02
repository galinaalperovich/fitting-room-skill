#!/usr/bin/env python3
"""Convert Experiment 1 records of the closet-full-of-skills study into a fittingroom run folder.

    python3 scripts/import_closet.py <closet-full-of-skills dir> haiku <out dir>

The import uses the study's summary records, not its raw logs, so the imported runs have no raw log and two
fields are approximations, both flagged in plan.json: `first_batch_target` (first recorded skill == target)
and the miss class "builtin_only" vs "no_tool_call" (from the recorded first tool). The primary
metric (`selected` = the study's `hit`) and termination are exact. The test suite checks that
fittingroom's analysis reproduces the published rates and intervals from this import.
"""
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "src"))
from fittingroom import __version__  # noqa: E402
from fittingroom.requests import freeze, normalize_rows  # noqa: E402

COND = {"alone": "alone", "pack20": "n20", "crowd200": "n220", "crowd1000": "n1020"}
SIZES = {"alone": 1, "n20": 20, "n220": 220, "n1020": 1020}


def main(src, model, out):
    os.makedirs(out, exist_ok=True)
    prompts = json.load(open(os.path.join(src, "skills", "prompts.json")))
    rows = [{"target": k.split(":")[1], "text": t} for k, ts in prompts.items() for t in ts]
    doc = freeze(normalize_rows(rows), source="closet-full-of-skills/prompts.json",
                 note="imported from the published study (Experiment 1)")
    doc["frozen_at"] = "2026-12-02T00:00:00+00:00"
    json.dump(doc, open(os.path.join(out, "requests.frozen.json"), "w"), indent=1)
    path = os.path.join(src, "skills", "%s.jsonl" % model)
    sha = hashlib.sha256(open(path, "rb").read()).hexdigest()
    cfg = "claude-code/%s/t3" % model
    n = 0
    with open(os.path.join(out, "runs.jsonl"), "w") as fh:
        for ln, line in enumerate(open(path), 1):
            r = json.loads(line)
            t = "skill:" + r["target"]
            comps = []
            for x in r.get("fired", []):
                c = "skill:" + x.split(":")[-1]
                if c not in comps:
                    comps.append(c)
            sub = r.get("sub")
            term = {"success": "completed", "error_max_turns": "turn_limit"}.get(sub, "harness_error" if sub or r.get("error") else "unknown")
            hit = bool(r["hit"])
            if hit:
                miss = None
            elif comps:
                miss = "other_skill"
            elif term == "turn_limit":
                miss = "turn_limit_no_component"
            elif r.get("first_tool") and r["first_tool"] != "Skill":
                miss = "builtin_only"
            else:
                miss = "no_tool_call"
            cond = COND[r["cond"]]
            rec = {"schema": "fittingroom.run/1", "attempt_id": "closet_%s_%d" % (model, ln), "config": cfg, "adapter": "claude-code",
                   "condition": cond, "request_id": "%s#%d" % (t, r["i"]), "rep": r.get("rep", 0), "attempt": 1, "kind": "skill",
                   "target": t, "accept": [t], "lexical_overlap": [], "n_installed": {"skills": SIZES[cond], "tools": 0},
                   "raw_log": None, "source": {"file": os.path.basename(path), "line": ln, "sha256": sha},
                   "termination": term, "infra_fail": term in ("harness_error", "unknown"), "error": r.get("error"),
                   "turn_cap": 3, "model_requested": model, "model_resolved": r.get("model_id"), "harness_version": r.get("cc_version"),
                   "calls": [], "server_calls": [], "exposure": {"reported": False},
                   "score": {"selected": hit, "first_batch_target": bool(comps) and comps[0] == t, "evidence_lines": [],
                             "components": comps, "first_batch": comps[:1], "not_installed": [],
                             "builtins": [r["first_tool"]] if r.get("first_tool") and r["first_tool"] != "Skill" else [],
                             "n_skill_reads": len(comps), "miss_class": miss},
                   "usage": None, "cost_usd": r.get("cost"), "cost_basis": "claude-code total_cost_usd (as recorded by the study)", "info": {}}
            fh.write(json.dumps(rec) + "\n"); n += 1
    plan = {"schema": "fittingroom.plan/1", "created": "2026-12-02", "fittingroom_version": __version__, "seed": 20261120,
            "conditions": ["alone", "n20", "n220", "n1020"], "condition_sizes": SIZES, "reps": 1,
            "stubs": {"style": "terminal"},
            "requests": {"path": "requests.frozen.json", "sha256": doc["sha256"], "n": doc["n_requests"], "source": doc["source"], "kinds": {"skill": doc["n_requests"]}},
            "catalog": {"sha256": "see closet-full-of-skills build.py", "n_skills": 1020, "n_tools": 0},
            "configs": {cfg: {"adapter": "claude-code", "model_requested": model, "harness_version": "2.1.332", "turn_cap": 3,
                              "observation_window": "--max-turns 3", "detector": "Skill tool_use (study run.py)"}},
            "imported_from": {"file": os.path.basename(path), "sha256": sha, "records": n,
                              "approximations": ["first_batch_target = first recorded skill is the target",
                                                 "builtin_only vs no_tool_call from the recorded first tool"]},
            "selection_label": "selection within the observation window, not answer quality"}
    json.dump(plan, open(os.path.join(out, "plan.json"), "w"), indent=1)
    print("imported %d records -> %s" % (n, out))


if __name__ == "__main__":
    main(*sys.argv[1:4])
