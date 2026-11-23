"""Request sets: formats, name-word overlap, freezing, tamper detection, generation filter."""
import json
import os
from types import SimpleNamespace as NS

import pytest

from fittingroom import requests as rq


def test_formats_and_kinds(tmp_path):
    rows = rq.normalize_rows(rq._rows_from_file(_w(tmp_path, "p.json", {"anthropics_skills:pdf": ["Merge a.pdf and b.pdf", "Split it"]})))
    assert [r["id"] for r in rows] == ["skill:pdf#0", "skill:pdf#1"] and rows[0]["lexical_overlap"] == ["pdf"]
    csv = tmp_path / "r.csv"
    csv.write_text("target,request,accept\ngithub.create_issue,File a bug,github.issue_write\n,What is 2+2?,\n")
    rows = rq.normalize_rows(rq._rows_from_file(str(csv)))
    assert rows[0]["kind"] == "tool" and rows[0]["accept"] == ["tool:github.create_issue", "tool:github.issue_write"]
    assert rows[1]["kind"] == "negative" and rows[1]["target"] is None and rows[1]["accept"] == []


def test_overlap_uses_name_words_with_light_stemming():
    assert rq.lexical_overlap("Audit the SEO of my site", "skill:seo-audit") == ["audit", "seo"]
    assert rq.lexical_overlap("Take screenshots of the page", "tool:playwright.browser_take_screenshot") == ["screenshot", "take"]
    assert rq.lexical_overlap("Why doesn't my page rank?", "skill:seo-audit") == []


def test_freeze_and_tamper(tmp_path):
    rows = rq.normalize_rows([{"target": "x", "text": "do it"}])
    doc = rq.freeze(rows, "test")
    p = _w(tmp_path, "f.json", doc)
    assert rq.load_frozen(p)["sha256"] == doc["sha256"]
    doc["requests"][0]["text"] = "do something else"
    p2 = _w(tmp_path, "g.json", doc)
    with pytest.raises(ValueError, match="edited after freezing"):
        rq.load_frozen(p2)
    with pytest.raises(ValueError, match="not a frozen"):
        rq.load_frozen(_w(tmp_path, "h.json", {"requests": rows}))


def test_duplicate_ids_rejected():
    with pytest.raises(ValueError):
        rq.normalize_rows([{"id": "a", "target": "x", "text": "1"}, {"id": "a", "target": "y", "text": "2"}])


def test_template_generation_filters_name_words(demo_catalog):
    res = rq.generate_template(demo_catalog, per_target=3)
    assert res["kept"], "some requests survive"
    for r in res["kept"]:
        assert rq.lexical_overlap(r["text"], r["target"]) == []
    assert all("shares name words" in r["reason"] for r in res["removed"])


def test_generate_with_claude_uses_isolated_headless_call(demo_catalog):
    seen = []

    def fake(cmd, **kw):
        seen.append((cmd, kw))
        return NS(stdout=json.dumps({"result": '["Combine my two invoices into one file", "Make a PDF of it", "Split the handbook by chapter"]'}))
    res = rq.generate_with_claude(demo_catalog.subset(["skill:pdf-tools"]), per_target=2, runner=fake)
    assert [r["text"] for r in res["kept"]] == ["Combine my two invoices into one file", "Split the handbook by chapter"]
    assert res["removed"][0]["text"] == "Make a PDF of it"
    cmd = seen[0][0]
    assert "--strict-mcp-config" in cmd and cmd[cmd.index("--setting-sources") + 1] == "project"


def _w(tmp_path, name, obj):
    p = tmp_path / name
    p.write_text(json.dumps(obj))
    return str(p)
