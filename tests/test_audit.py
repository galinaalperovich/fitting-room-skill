"""Static audit: budgets, look-alikes, duplicates, missing when-to-use wording."""
import os

from fittingroom.audit import claude_listing, codex_listing, HARNESS_LIMITS, run_audit
from fittingroom.catalog import Catalog, Skill, Tool


def test_demo_audit(demo_catalog):
    a = run_audit(demo_catalog)
    cb = a["harness_budgets"]["claude-code"]
    assert cb["fits"] and cb["budget_chars"] == 24000  # measured room for installed skills
    assert a["harness_budgets"]["codex"]["budget_tokens"] == 5440  # min(2% of 272,000, 10,000)
    no_when = [s["name"] for s in a["skills"]["per_skill"] if "no-when-to-use-wording" in s["issues"]]
    assert no_when == ["regex-helper"]  # sql-optimizer says it in its when_to_use field
    pairs = {(p["a"], p["b"]) for p in a["lookalikes"]}
    assert ("skill:changelog-writer", "skill:release-notes") in pairs
    assert a["mcp"]["servers"] == 3 and a["mcp"]["tools"] == 5 and a["mcp"]["definition_tokens_est"] > 0


def test_over_budget_ranges_and_cap():
    skills = [Skill(name="s%04d" % i, description=("Use when the user wants thing %d. " % i) * (1 + i % 5)) for i in range(400)]
    skills.append(Skill(name="long", description="Use when x. " + "y" * 2000))
    cb = claude_listing(skills, HARNESS_LIMITS["claude-code"])
    assert not cb["fits"] and cb["descriptions_truncated_by_cap"] == 1
    assert 0 < cb["descriptions_dropped_min"] <= cb["descriptions_dropped_max"] <= len(skills)
    cx = codex_listing(skills, dict(HARNESS_LIMITS["codex"], context_window_tokens=1_000_000))
    assert cx["budget_tokens"] == 10_000 and not cx["fits"]
    assert cx["avg_description_chars_if_shortened_evenly"] < 100


def test_duplicates_builtin_clash_and_config_without_definitions(tmp_path):
    for root in ("a", "b"):
        d = tmp_path / root / "debug"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text("---\nname: debug\ndescription: Find bugs. Use when tests fail.\n---\nbody\n")
    bad = tmp_path / "a" / "Bad_Name"
    bad.mkdir()
    (bad / "SKILL.md").write_text("no frontmatter here")
    cat = Catalog.load([str(tmp_path / "a"), str(tmp_path / "b")], [])
    a = run_audit(cat, {"github": {"command": "x"}})
    assert list(a["duplicates"]["skill_names"]) == ["debug"]
    assert a["duplicates"]["builtin_name_clashes"] == ["debug"]
    assert a["mcp"]["config_servers_without_definitions"] == ["github"]
    issues = {s["name"]: s["issues"] for s in a["skills"]["per_skill"]}
    assert any(i.startswith("frontmatter") for i in issues["Bad_Name"]) and "no-description" in issues["Bad_Name"]
