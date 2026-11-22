"""Codex detector on synthetic `codex exec --json` streams (see fixtures/README.md)."""
import pytest
from conftest import lines

from skillcheck.adapters.codex import CodexAdapter, parse_jsonl
from skillcheck.score import score


def test_skill_read_proxy():
    tr = parse_jsonl(lines("codex_skill_read.jsonl"))
    assert [(c.kind, c.name, c.step, c.line, c.status) for c in tr.calls] == [
        ("builtin", "shell", 0, 5, "exit=0"), ("skill", "pdf-tools", 1, 7, "exit=0")]
    assert tr.termination == "completed"
    assert tr.usage["cache_write_input_tokens"] == 13221
    sc = score(tr, {"kind": "skill", "accept": ["skill:pdf-tools"]}, ["skill:pdf-tools", "skill:commit-writer"])
    assert sc["selected"] and sc["first_batch_target"] and sc["evidence_lines"] == [7]


def test_multi_read_failed_read_discovery_mcp_and_web():
    tr = parse_jsonl(lines("codex_multi_read_and_mcp.jsonl"))
    got = [(c.kind, c.name, c.step, c.line, c.status) for c in tr.calls]
    assert got == [("skill", "release-notes", 0, 4, "exit=0"), ("skill", "changelog-writer", 0, 4, "exit=0"),
                   ("skill", "ghost-skill", 0, 5, "exit=1"), ("discovery", "list_mcp_resources", 1, 8, "completed"),
                   ("tool", "github.create_issue", 2, 10, "failed"), ("builtin", "web_search", 3, 12, None)]
    installed = ["skill:release-notes", "skill:changelog-writer", "tool:github.create_issue"]
    sc = score(tr, {"kind": "skill", "accept": ["skill:release-notes"]}, installed)
    assert sc["selected"] and sc["n_skill_reads"] == 3 and sc["not_installed"] == ["skill:ghost-skill"]
    sc2 = score(tr, {"kind": "tool", "accept": ["tool:github.create_issue"]}, installed)
    assert sc2["selected"] and not sc2["first_batch_target"]  # skills were read first


def test_rate_limit():
    assert parse_jsonl(lines("codex_rate_limit.jsonl")).termination == "api_error"


def test_codex_needs_scratch_home(tmp_path):
    with pytest.raises(ValueError):
        CodexAdapter(model="gpt-6-astra")
    a = CodexAdapter(model="gpt-6-astra", codex_home=str(tmp_path), codex_bin="codex")
    servers = {"github": {"command": "/usr/bin/python3", "args": ["-I", "stub.py", "github", "t.json"]}}
    cmd, env, stdin = a.command("Open an issue", "/ws", "/cfg", servers, {})
    assert env == {"CODEX_HOME": str(tmp_path)} and a.paid
    assert cmd[:5] == ["codex", "exec", "--json", "--ephemeral", "--skip-git-repo-check"]
    assert "--ignore-user-config" in cmd and cmd[cmd.index("-s") + 1] == "read-only"
    assert 'mcp_servers.github.command="/usr/bin/python3"' in cmd
    assert cmd[-1] == "Open an issue"
