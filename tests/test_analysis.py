"""Analysis on a fixture dataset: Experiment 1 Haiku records of the published study, imported with
scripts/import_closet.py. fittingroom must reproduce the published rates and 95% intervals exactly
(closet-full-of-skills METHODOLOGY.md, section 9.1)."""
import json
import os

import pytest
from conftest import FIX

from fittingroom.analysis import paired, rate, retain, summarize, wilson

CLOSET = os.path.join(FIX, "closet_haiku_e1")
r1 = lambda x: round(100 * x, 1)


@pytest.fixture(scope="module")
def s():
    return summarize(CLOSET)


def test_published_rates_and_intervals(s):
    got = {r["condition"]: (r["k"], r["n"], r1(r["rate"]), r1(r["ci_lo"]), r1(r["ci_hi"])) for r in s["rates"]}
    assert got == {"alone": (94, 120, 78.3, 70.8, 85.0), "n20": (57, 120, 47.5, 38.3, 56.7),
                   "n220": (30, 120, 25.0, 18.3, 32.5), "n1020": (19, 120, 15.8, 9.2, 22.5)}


def test_published_paired_change(s):
    p = next(p for p in s["paired"] if p["from_condition"] == "alone" and p["to_condition"] == "n1020")
    assert (r1(p["diff"]), r1(p["ci_lo"]), r1(p["ci_hi"]), p["requests_worse"], p["requests_better"]) == (-62.5, -71.7, -53.3, 76, 1)
    assert all(p["diff"] < 0 for p in s["paired"])


def test_turn_limits_and_misses(s):
    tl = {r["condition"]: (r["turn_limited"], r["turn_limited_with_target"]) for r in s["rates"]}
    assert tl == {"alone": (13, 8), "n20": (32, 6), "n220": (53, 6), "n1020": (60, 4)}  # published: 13 (8) ... 60 (4)
    m = next(m for m in s["misses"] if m["condition"] == "n1020")
    assert m["selected"] + sum(m[k] for k in ("other_skill", "other_tool", "turn_limit_no_component", "builtin_only", "no_tool_call")) == 120
    # published (METHODOLOGY 9.1): 101 misses = 4 alternatives + 44 no skill (completed) + 53 no skill (turn-limited)
    assert m["other_skill"] == 4 and m["turn_limit_no_component"] == 53 and m["builtin_only"] + m["no_tool_call"] == 44


def test_at_risk_and_per_target(s):
    assert len(s["per_target"]) == 20
    assert s["at_risk"] and all(a["largest_condition"] == "n1020" for a in s["at_risk"])


def test_wilson_used_when_all_agree():
    rows = [{"request_id": "r%d" % i, "selected": True} for i in range(120)]
    res = rate(rows, "selected", {})
    assert res["ci_method"].startswith("Wilson") and (r1(res["ci_lo"]), r1(res["ci_hi"])) == (96.9, 100.0)  # the study's GPT alone
    assert tuple(round(x, 4) for x in wilson(0, 10)) == (0.0, 0.2775)


def test_paired_degenerate_and_reps_averaged():
    a = [{"request_id": "x", "selected": True}, {"request_id": "x", "selected": False}, {"request_id": "y", "selected": True}]
    b = [{"request_id": "x", "selected": False}, {"request_id": "x", "selected": False}, {"request_id": "y", "selected": True}]
    p = paired(a, b, "selected", {})
    assert p["n_pairs"] == 2 and p["diff"] == pytest.approx(-0.25) and p["requests_worse"] == 1 and p["requests_same"] == 1
    same = paired(a, a, "selected", {})
    assert same["ci_method"].startswith("not estimable") and same["ci_lo"] is None and same["diff"] == 0


def test_retry_rule_keeps_first_valid_attempt_never_by_outcome():
    base = {"config": "c", "condition": "alone", "request_id": "r", "rep": 0}
    att = [dict(base, attempt_id="1", infra_fail=True), dict(base, attempt_id="2", infra_fail=False),
           dict(base, attempt_id="3", infra_fail=False), dict(base, request_id="q", attempt_id="4", infra_fail=True)]
    kept, failed = retain(att)
    assert [k["attempt_id"] for k in kept] == ["2"] and [f["attempt_id"] for f in failed] == ["4"]
