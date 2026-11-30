import pytest
"""Reports: from a fresh mock run (raw logs re-checked) and from the imported study data."""
import json
import os

from conftest import DEMO, FIX

from fittingroom.adapters import MockAdapter
from fittingroom.audit import run_audit
from fittingroom.report import write_report
from fittingroom.requests import _rows_from_file, freeze, normalize_rows
from fittingroom.runner import Runner


def test_report_from_mock_run(tmp_path, demo_catalog):
    doc = freeze(normalize_rows(_rows_from_file(os.path.join(DEMO, "requests.json"))), "demo")
    p = tmp_path / "req.json"; p.write_text(json.dumps(doc))
    Runner(str(tmp_path / "run"), demo_catalog, doc, str(p), [MockAdapter()], ["alone", "full"], log=lambda *a: None,
           audit=run_audit(demo_catalog)).run()
    res = write_report(str(tmp_path / "run"))
    assert res["verification"]["checked"] == 30 and not res["verification"]["mismatches"]
    html = open(os.path.join(res["out_dir"], "index.html")).read()
    assert "What this measures:" in html and "not whether the answer was good" in html
    assert "<script src" not in html and "<link" not in html  # self-contained
    assert "Control requests" in html and "raw logs" in html and "checked against their raw logs" in html
    for f in ("rates.csv", "paired.csv", "misses.csv", "per_target.csv", "runs.csv", "summary.json"):
        assert os.path.exists(os.path.join(res["out_dir"], f))
    s = json.load(open(os.path.join(res["out_dir"], "summary.json")))
    assert s["plan"]["requests"]["sha256"] == doc["sha256"] and s["seed"] == 20261120


def test_report_detects_tampered_raw_log(tmp_path, demo_catalog):
    doc = freeze(normalize_rows([{"target": "pdf-tools", "text": "Combine invoice-jan and invoice-feb into one document."}]), "t")
    p = tmp_path / "req.json"; p.write_text(json.dumps(doc))
    Runner(str(tmp_path / "run"), demo_catalog, doc, str(p), [MockAdapter()], ["full"], log=lambda *a: None).run()
    rec = json.loads(open(tmp_path / "run" / "runs.jsonl").read().splitlines()[0])
    raw = tmp_path / "run" / rec["raw_log"]
    raw.write_text(raw.read_text().replace('"load_skill"', '"Read"'))
    v = write_report(str(tmp_path / "run"))["verification"]
    assert v["raw_hash_mismatch"] and v["mismatches"]


def test_report_from_imported_study(tmp_path):
    res = write_report(os.path.join(FIX, "closet_haiku_e1"), str(tmp_path / "rep"))
    assert res["retained"] == 480 and res["verification"]["checked"] == 0
    assert "78.3%" in open(tmp_path / "rep" / "index.html").read()


def test_demo_report_has_skill_by_skill_view(tmp_path):
    """The committed 30 + 30 demo: a forest plot sorted by the drop, request cards, and request-weighted rates."""
    run = os.path.join(os.path.dirname(__file__), "..", "demo-report", "run")
    res = write_report(run, str(tmp_path / "rep"))
    assert res["verification"]["matching"] == res["retained"] and not res["verification"]["mismatches"]
    html = open(tmp_path / "rep" / "index.html").read()
    forest = html[html.index("<h2>Skill by skill</h2>"):html.index("<h2>Picked less often")]
    assert html.index("<h2>What the agent did</h2>") < html.index("<h2>Skill by skill</h2>")
    # biggest drop first among skills; unchanged ones after
    assert forest.index(">grill-me<") < forest.index(">tdd<") < forest.index(">json-canvas<")
    assert html.index('class="status') < html.index('class="answer"') and "✓ Complete" in html
    assert 'href="#t-skill-tdd"' in html and 'class="ar down"' in html
    cards = html[html.index("<h2>Picked less often"):html.index("<h2>Details</h2>")]
    assert "Add a discount code feature to the cart, and do it test-first." in cards
    assert "Test-driven development." in cards  # the description the agent saw
    assert "Next test:" in cards and "re-runs" in cards
    assert 'href="' in cards and "/raw/" in cards  # links to the raw logs of misses
    s = json.load(open(tmp_path / "rep" / "summary.json"))
    tdd = next(t for t in s["per_target"] if t["target"] == "skill:tdd")
    assert tdd["change_pairs"] == 6 and tdd["change_lo"] <= tdd["change"] <= tdd["change_hi"] < 0
    assert tdd["change"] == pytest.approx(tdd["rate_full"] - tdd["rate_alone"])
    # the headline uses the planned runs only; the extra runs are a separate stability check
    for r in s["rates"]:
        assert r["ci_lo"] - 1e-9 <= r["rate"] <= r["ci_hi"] + 1e-9, r
        assert r["n"] == r["n_requests"]
    assert s["status"]["state"] == "complete" and s["stability"]["requests"] == 21
