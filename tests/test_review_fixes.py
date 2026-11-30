"""Regression tests for the release review: which runs count, one metric everywhere, invocation
settings kept, incomplete runs flagged, honest intervals, and the spend budget."""
import json
import os
import random

import pytest

from fittingroom.analysis import rate, summarize, wilson
from fittingroom.catalog import Catalog, read_skill
from fittingroom.cost import Ledger
from fittingroom.report import render_html, write_report
from fittingroom.workspace import write_skills


def rec(cond, rid, rep, sel, target="skill:a", raw=None):
    return {"schema": "fittingroom.run/1", "attempt_id": "%s_%s_%d" % (cond, rid, rep), "config": "mock/x", "adapter": "mock",
            "condition": cond, "request_id": rid, "rep": rep, "attempt": 1, "kind": "skill", "target": target,
            "accept": [target], "lexical_overlap": [], "n_installed": {"skills": 1, "tools": 0}, "raw_log": raw,
            "score": {"selected": sel, "first_batch_target": sel, "evidence_lines": [], "components": [target] if sel else [],
                      "builtins": [] if sel else ["Read"], "miss_class": None if sel else "builtin_only"},
            "termination": "completed", "infra_fail": False, "cost_usd": None, "cost_basis": "not reported", "exposure": {}}


def make_run(tmp_path, recs, n_requests, reps=1, conditions=("alone", "full"), skills=None, target="skill:a"):
    d = tmp_path / "run"
    d.mkdir()
    reqs = [{"id": "r%d" % i, "target": target, "kind": "skill", "text": "request %d" % i, "index": i} for i in range(n_requests)]
    (d / "requests.frozen.json").write_text(json.dumps({"requests": reqs}))
    (d / "plan.json").write_text(json.dumps({"reps": reps, "conditions": list(conditions), "configs": {"mock/x": {"adapter": "mock"}},
                                             "condition_sizes": {"alone": 1, "full": 2}, "seed": 1}))
    (d / "catalog.json").write_text(json.dumps({"skills": skills or [{"name": "a", "description": "A."}], "tools": []}))
    (d / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
    return str(d)


def test_extra_runs_do_not_pull_the_result_toward_no_change(tmp_path):
    """80% alone, 40% full, two extra pairs only after a disagreement: mixing them in would report about -28 points."""
    rnd = random.Random(7)
    recs = []
    for i in range(600):
        a, f = rnd.random() < 0.8, rnd.random() < 0.4
        recs += [rec("alone", "r%d" % i, 0, a), rec("full", "r%d" % i, 0, f)]
        if a != f:
            for k in (1, 2):
                recs += [rec("alone", "r%d" % i, k, rnd.random() < 0.8), rec("full", "r%d" % i, k, rnd.random() < 0.4)]
    s = summarize(make_run(tmp_path, recs, 600), b=50)
    p = next(p for p in s["paired"] if p["requests"] == "all")
    assert p["diff"] == pytest.approx(-0.40, abs=0.05)
    assert p["rate_to"] - p["rate_from"] == pytest.approx(p["diff"])
    assert s["stability"]["requests"] > 0 and s["status"]["extra_runs"] == 4 * s["stability"]["requests"]


def test_one_metric_everywhere_even_with_uneven_runs(tmp_path):
    """alone [1] and [1,0,0], full [0] and [1,1,1]: pooled runs rise, the request-weighted rate falls; every part must agree."""
    recs = [rec("alone", "r0", 0, True), rec("full", "r0", 0, False),
            rec("alone", "r1", 0, True), rec("alone", "r1", 1, False), rec("alone", "r1", 2, False),
            rec("full", "r1", 0, True), rec("full", "r1", 1, True), rec("full", "r1", 2, True)]
    run = make_run(tmp_path, recs, 2, reps=3)
    s = summarize(run, b=50)
    t = s["per_target"][0]
    p = next(p for p in s["paired"] if p["requests"] == "all")
    assert t["change"] == pytest.approx(t["rate_full"] - t["rate_alone"]) and t["change"] == pytest.approx(p["diff"]) and t["change"] < 0
    assert s["status"]["state"] == "partial"  # r0 has 1 of 3 planned runs
    html = render_html(s, {"checked": 0, "mismatches": []})
    assert "Picked less often with everything installed" in html and "Partial run" in html


def test_invocation_settings_are_kept_in_stand_ins(tmp_path):
    src = tmp_path / "src" / "manual"
    (src / "agents").mkdir(parents=True)
    (src / "SKILL.md").write_text("---\nname: manual\ndescription: Do x.\ndisable-model-invocation: true\n---\nbody\n")
    (src / "agents" / "openai.yaml").write_text("policy:\n  allow_implicit_invocation: false\n")
    sk = read_skill(str(src / "SKILL.md"))
    assert sk.explicit_only and sk.policy == {"disable-model-invocation": True, "allow_implicit_invocation": False}
    for layout, base in (("claude", ".claude"), ("codex", ".agents")):
        ws = tmp_path / layout
        write_skills(str(ws), [sk], layout, "stub")
        text = (ws / base / "skills" / "manual" / "SKILL.md").read_text()
        assert "disable-model-invocation: true" in text
    assert "allow_implicit_invocation: false" in (tmp_path / "codex" / ".agents" / "skills" / "manual" / "agents" / "openai.yaml").read_text()
    assert Catalog([sk], []).manifest()["items"][0]["policy"]


def test_explicit_only_targets_are_not_scored(tmp_path):
    recs = [rec("alone", "r0", 0, False), rec("full", "r0", 0, False)]
    s = summarize(make_run(tmp_path, recs, 1, skills=[{"name": "a", "description": "A.", "policy": {"disable-model-invocation": True}}]), b=50)
    assert s["explicit_only"] == ["skill:a"] and not s["rates"] and not s["per_target"]
    assert "Not tested" in render_html(s, {"checked": 0, "mismatches": []})


def test_no_pairs_means_no_comparison(tmp_path):
    recs = [rec("alone", "r0", 0, True), rec("full", "r1", 0, False)]
    s = summarize(make_run(tmp_path, recs, 120), b=50)
    assert s["status"]["state"] == "no comparison" and not s["paired"]
    html = render_html(s, {"checked": 0, "mismatches": []})
    body = html[html.index("<main>"):]
    assert "No comparison is available" in body and "100%" not in body.split("No comparison is available")[0]


def test_missing_raw_log_is_not_verified(tmp_path):
    recs = [rec("alone", "r0", 0, True, raw="raw/missing.jsonl"), rec("full", "r0", 0, True, raw="raw/missing2.jsonl")]
    run = make_run(tmp_path, recs, 1)
    s = summarize(run, b=50)
    html = render_html(s, {"checked": 1, "matching": 1, "mismatches": [], "without_raw_log": 1, "raw_hash_mismatch": []})
    assert "not fully verified" in html and "✓" not in html


def test_intervals_count_requests_not_runs():
    rows = [{"request_id": "r%d" % i, "selected": True} for i in range(6) for _ in range(100)]
    r = rate(rows, "selected", {})
    assert r["n_requests"] == 6 and r["ci_lo"] == pytest.approx(wilson(6, 6)[0]) and r["ci_lo"] < 0.62


def test_budget_charges_unknown_cost_and_reports_overrun(tmp_path):
    led = Ledger(str(tmp_path / "ledger.jsonl"), 1.0)
    assert led.try_reserve(0.2)
    led.settle(0.2, "a", 1.5, "x", "c", "full")
    assert led.spent == pytest.approx(1.5) and led.over_estimate == pytest.approx(1.3) and not led.try_reserve(0.01)
    led2 = Ledger(str(tmp_path / "l2.jsonl"), 1.0)
    led2.try_reserve(0.3); led2.settle(0.3, "b", None, "x", "c", "full")
    assert led2.spent == pytest.approx(0.3)
    assert Ledger(str(tmp_path / "l2.jsonl"), 1.0).spent == pytest.approx(0.3)  # resumes with the charged amount
