"""The free listing check: parsers, the stand-in server end to end, and the pieces around it."""
import json
import os
import sys

from conftest import DEMO

from fittingroom.adapters import ClaudeCodeAdapter, CodexAdapter
from fittingroom.catalog import Catalog, installed_skill_roots
from fittingroom.listing import (CLAUDE_MARK, capture_collection, capture_for_run, parse_claude_listing,
                                 parse_codex_listing, status_of)
from fittingroom.report import what_to_try
from fittingroom.runner import components_for, restore_usage


def test_claude_listing_parser():
    body = {"messages": [{"role": "user", "content": [{"type": "text", "text": "x\n%s\n- pdf: Work with PDF files\n- tdd\n- seo: Audit: pages\n\nmore" % CLAUDE_MARK}]}]}
    assert parse_claude_listing(body) == {"pdf": "Work with PDF files", "tdd": "", "seo": "Audit: pages"}
    assert parse_claude_listing({"messages": [{"role": "user", "content": "hi"}]}) is None


def test_codex_listing_parser_ignores_prose_that_quotes_the_heading():
    prose = 'Skills are listed under "### Available skills".\n- not: a skill'
    real = "## Skills\n### Available skills\n- pdf: Work with PDF files (file: r0/pdf/SKILL.md)\n- tdd (file: r0/tdd/SKILL.md)\n### How to use\n- step: one"
    body = {"input": [{"role": "developer", "content": [{"type": "input_text", "text": prose}, {"type": "input_text", "text": real}]}]}
    assert parse_codex_listing(body) == {"pdf": "Work with PDF files", "tdd": ""}


def test_status_of():
    d = "Merge, split and fill PDF files. Use when the user mentions a PDF."
    assert status_of(None, d) == "not listed" and status_of("", d) == "name only"
    assert status_of(d[:20], d) == "description cut" and status_of(d, d) == "described"


class FakeHarness:
    """Stands in for a harness: posts a listing built from the folder it is started in, names only past 2 skills."""
    name, layout = "fake", "claude"
    SCRIPT = (
        "import json,os,sys,urllib.request\n"
        "names=sorted(os.listdir('.claude/skills'))\n"
        "lines=['- %s: described here' % n if i < 2 else '- %s' % n for i, n in enumerate(names)]\n"
        "body={'stream': False, 'messages': [{'role': 'user', 'content': MARK + '\\n' + '\\n'.join(lines) + '\\n\\nend'}]}\n"
        "req=urllib.request.Request('http://127.0.0.1:%s/v1/messages' % sys.argv[1], json.dumps(body).encode(), {'Content-Type': 'application/json'})\n"
        "urllib.request.urlopen(req).read()\n").replace("MARK", repr(CLAUDE_MARK))

    def capture_command(self, request, ws, cfg, port):
        return [sys.executable, "-c", self.SCRIPT, str(port)], {}, None


def test_capture_end_to_end_with_a_fake_harness(demo_catalog):
    res = capture_collection(FakeHarness(), demo_catalog)
    n = len(demo_catalog.skills)
    assert res["installed"] == n and res["entries"] == n and res["entries_with_description"] == 2
    assert res["counts"].get("name only") == n - 2
    reqs = {"a": {"target": demo_catalog.skills[-1].id, "kind": "skill"}}
    rows = capture_for_run({"fake/x": FakeHarness()}, demo_catalog, ["alone", "full"], reqs, list(demo_catalog.ids), components_for)
    by = {r["condition"]: r for r in rows}
    assert by["alone"]["entries"] == 1 and by["alone"]["status"] != "name only"
    assert by["full"]["status"] == "name only" and by["full"]["installed_skills"] == n


def test_restore_usage_touches_only_the_tested_skills(tmp_path):
    run = tmp_path / "run"; run.mkdir()
    (run / "usage_before.json").write_text(json.dumps({"skills": {"tdd": {"usageCount": 3}, "pdf": None}}))
    cfg = tmp_path / "claude.json"
    cfg.write_text(json.dumps({"other": 1, "skillUsage": {"tdd": {"usageCount": 9}, "pdf": {"usageCount": 2}, "mine": {"usageCount": 5}}}))
    assert "would restore 2" in restore_usage(str(run), dry_run=True, config_path=str(cfg))
    assert json.loads(cfg.read_text())["skillUsage"]["tdd"]["usageCount"] == 9  # a dry run writes nothing
    assert "restored 2" in restore_usage(str(run), dry_run=False, config_path=str(cfg))
    doc = json.loads(cfg.read_text())
    assert doc == {"other": 1, "skillUsage": {"tdd": {"usageCount": 3}, "mine": {"usageCount": 5}}}
    assert os.path.exists(str(cfg) + ".fittingroom-backup")


def test_installed_skill_roots(tmp_path):
    home = tmp_path / "home"
    plug = home / ".claude" / "plugins" / "cache" / "m" / "p" / "1.0"
    for d in (home / ".claude" / "skills", plug / "skills", home / ".codex" / "skills"):
        d.mkdir(parents=True)
    (home / ".claude" / "plugins" / "installed_plugins.json").write_text(json.dumps({"plugins": {"p@m": [{"installPath": str(plug)}]}}))
    cc = installed_skill_roots("claude-code", home=str(home), cwd=str(tmp_path))
    assert cc == [str(home / ".claude" / "skills"), str(plug / "skills")]
    os.environ.pop("CODEX_HOME", None)
    assert installed_skill_roots("codex", home=str(home), cwd=str(tmp_path)) == [str(home / ".codex" / "skills")]


def test_run_commands_carry_the_new_defaults(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    a = ClaudeCodeAdapter(model="haiku", listing_budget_chars=50000, turns_by_kind={"skill": 3, "tool": 8})
    cmd, env, _ = a.command("hi", str(tmp_path), str(tmp_path), {}, {"kind": "tool"})
    assert cmd[cmd.index("--max-turns") + 1] == "8" and env == {"SLASH_COMMAND_TOOL_CHAR_BUDGET": "50000"}
    assert ClaudeCodeAdapter().max_turns == 8 and "shared" in a.describe()["usage_record"]
    iso = ClaudeCodeAdapter(isolate_config=True)
    _, env, _ = iso.command("hi", str(tmp_path), str(tmp_path), {}, {})
    assert os.path.exists(os.path.join(env["CLAUDE_CONFIG_DIR"], ".claude.json"))
    c = CodexAdapter(codex_home=str(tmp_path), skill_tokens=10000)
    cmd, _, _ = c.command("hi", str(tmp_path), str(tmp_path), {}, {})
    assert 'web_search="disabled"' in cmd and "skills.max_context_tokens=10000" in cmd and cmd[-1] == "hi"
    cap, _, _ = c.capture_command("hi", str(tmp_path), str(tmp_path), 1234)
    assert cap[-1] == "hi" and any("127.0.0.1:1234" in x for x in cap)


def test_what_to_try_follows_the_evidence():
    ok = lambda c: {"condition": c, "selected": True, "components": ["skill:a"], "builtins": [], "miss_class": None}
    miss = {"condition": "full", "selected": False, "components": [], "builtins": ["Glob"], "miss_class": "builtin_only"}
    alone3 = [ok("alone")] * 3
    cut = what_to_try("skill:a", alone3 + [miss], "full", {"status": "name only"}, set(), "Use when x", -0.3)
    assert "name only" in cut and "Next test" in cut
    weak = what_to_try("skill:a", [ok("alone"), dict(miss, condition="alone"), dict(miss, condition="alone"), miss], "full", None, set(), "", -0.3)
    assert "even when it was the only skill installed" in weak and "does not match" in weak and "Possibilities" in weak
    other = dict(miss, components=["skill:b"], miss_class="other_skill")
    t = what_to_try("skill:a", alone3 + [other, other], "full", None, set(), "", -0.6)
    assert "<code>b</code>" in t and "accept" in t and "keep one" not in t
    # one look-alike pick among many built-in misses must not dominate
    mixed = what_to_try("skill:a", alone3 + [miss] * 5 + [other], "full", None, set(), "", -0.8)
    assert mixed.index("5 used only built-in tools") < mixed.index("<code>b</code>") and "accept</code> list" not in mixed
    assert "No clear change" in what_to_try("skill:a", alone3 + [ok("full")], "full", None, set(), "", 0.0)


def test_confirm_flips_adds_runs_only_for_changed_requests(tmp_path, demo_catalog):
    import json as _j
    from fittingroom.adapters import MockAdapter
    from fittingroom.requests import _rows_from_file, freeze, normalize_rows
    from fittingroom.runner import Runner
    doc = freeze(normalize_rows(_rows_from_file(os.path.join(DEMO, "requests.json"))), "demo")
    p = tmp_path / "req.json"; p.write_text(_j.dumps(doc))
    r = Runner(str(tmp_path / "run"), demo_catalog, doc, str(p), [MockAdapter()], ["alone", "full"], log=lambda *a: None, confirm=2)
    r.run()
    recs = [_j.loads(x) for x in open(tmp_path / "run" / "runs.jsonl")]
    first = {(x["condition"], x["request_id"]): x["score"]["selected"] for x in recs if x["rep"] == 0}
    flipped = {rid for (c, rid), s in first.items() if c == "full" and ("alone", rid) in first and s != first[("alone", rid)]}
    extra = {(x["condition"], x["request_id"], x["rep"]) for x in recs if x["rep"] > 0}
    assert extra == {(c, rid, k) for rid in flipped for c in ("alone", "full") for k in (1, 2)}
