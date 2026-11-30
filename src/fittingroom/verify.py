"""Re-derive every retained run's score from its raw log and compare with what runs.jsonl says.

This is the audit trail check behind each report: if detectors, condition composition or scoring
had drifted from what was recorded, the mismatches are listed in the report.
"""
from __future__ import annotations

import json
import os
from typing import List

from .adapters import ADAPTERS, build_index
from .adapters.base import finalize_termination, raw_header_footer, read_raw
from .adapters.claude_code import parse_stream
from .adapters.codex import parse_jsonl
from .adapters.custom import parse_events
from .catalog import Catalog, Skill, Tool, canonical_json, sha256_text
from .runner import components_for, filler_order
from .score import score

PARSERS = {"claude-code": parse_stream, "codex": parse_jsonl, "custom": parse_events, "mock": parse_events}


def load_catalog(run_dir: str):
    p = os.path.join(run_dir, "catalog.json")
    if not os.path.exists(p):
        return None
    d = json.load(open(p, encoding="utf-8"))
    skills = [Skill(name=s["name"], description=s.get("description", ""), when_to_use=s.get("when_to_use", ""),
                    policy=s.get("policy") or {}) for s in d["skills"]]
    tools = [Tool(server=t["server"], name=t["name"], description=t.get("description", ""), input_schema=t.get("inputSchema") or {})
             for t in d["tools"]]
    return Catalog(skills, tools)


def verify(run_dir: str, retained: List[dict]) -> dict:
    catalog = load_catalog(run_dir)
    plan_p = os.path.join(run_dir, "plan.json")
    req_p = os.path.join(run_dir, "requests.frozen.json")
    if catalog is None or not os.path.exists(plan_p) or not os.path.exists(req_p):
        return {"checked": 0, "note": "catalog.json, plan.json or requests.frozen.json missing (imported data has no raw logs)",
                "mismatches": [], "without_raw_log": len(retained)}
    plan = json.load(open(plan_p, encoding="utf-8"))
    requests = {r["id"]: r for r in json.load(open(req_p, encoding="utf-8"))["requests"]}
    order = filler_order(catalog, plan["seed"])
    index = build_index(catalog)
    # Imported runs (scripts/import_closet_mcp.py) record the installed set each run was shown, read from the
    # log's init event, in installed_sets.json keyed by its sha256, instead of a seeded condition.
    sets_p = os.path.join(run_dir, "installed_sets.json")
    installed_sets = json.load(open(sets_p, encoding="utf-8")) if os.path.exists(sets_p) else {}
    checked, mismatches, missing_raw, hash_bad = 0, [], 0, []
    for r in retained:
        raw = r.get("raw_log")
        if not raw or not os.path.exists(os.path.join(run_dir, raw)):
            missing_raw += 1
            continue
        path = os.path.join(run_dir, raw)
        from .runner import file_sha256
        if r.get("raw_sha256") and file_sha256(path) != r["raw_sha256"]:
            hash_bad.append(r["attempt_id"])
        lines = read_raw(path)
        _, footer = raw_header_footer(lines)
        trace = finalize_termination(PARSERS[r["adapter"]](lines, index), footer)
        req = requests[r["request_id"]]
        if r.get("condition_sha256") in installed_sets:
            comps = installed_sets[r["condition_sha256"]]
        else:
            comps = components_for(r["condition"], req, catalog, order)
        problems = []
        if sha256_text(canonical_json(sorted(comps))) != r.get("condition_sha256"):
            problems.append("installed set differs from the recorded condition")
        sc = score(trace, req, comps)
        for k in ("selected", "first_batch_target", "miss_class", "components", "evidence_lines"):
            if sc.get(k) != r["score"].get(k):
                problems.append("%s: raw=%r recorded=%r" % (k, sc.get(k), r["score"].get(k)))
        if r["termination"] != "exposure_error" and trace.termination != r["termination"]:
            problems.append("termination: raw=%r recorded=%r" % (trace.termination, r["termination"]))
        checked += 1
        if problems:
            mismatches.append({"attempt_id": r["attempt_id"], "problems": problems})
    return {"checked": checked, "matching": checked - len(mismatches), "mismatches": mismatches,
            "without_raw_log": missing_raw, "raw_hash_mismatch": hash_bad}
