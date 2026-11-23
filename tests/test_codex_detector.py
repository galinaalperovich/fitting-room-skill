"""Codex detector on recorded and synthetic `codex exec --json` streams (see fixtures/README.md)."""
import json

import pytest
from conftest import lines

from fittingroom.adapters.base import Trace
from fittingroom.adapters.codex import CodexAdapter, parse_jsonl
from fittingroom.cost import PRICES, cost_from_usage
from fittingroom.runner import Runner
from fittingroom.score import score

BLOCKED = "failed: MCP tool call requires approval, but approval policy is never"


def test_recorded_skill_read_web_search_and_shell():
    tr = parse_jsonl(lines("codex_recorded_skill_read.jsonl"))
    assert [(c.kind, c.name, c.step, c.line, c.status) for c in tr.calls] == [
        ("skill", "regex-helper", 0, 5, "exit=0"), ("builtin", "web_search", 1, 7, None), ("builtin", "shell", 2, 9, "exit=0")]
    assert tr.termination == "completed" and tr.error is None and tr.info["thread_id"] == "<thread id>"
    assert tr.usage == {"input_tokens": 59020, "cached_input_tokens": 41903, "cache_write_input_tokens": 17105,
                        "output_tokens": 945, "reasoning_output_tokens": 362}
    # what the runner recorded for this run (output_tokens already include reasoning tokens)
    assert round(cost_from_usage(tr.usage, PRICES["gpt-6-astra"]), 6) == 0.303086
    sc = score(tr, {"kind": "skill", "accept": ["skill:regex-helper"]}, ["skill:regex-helper"])
    assert sc["selected"] and sc["first_batch_target"] and sc["evidence_lines"] == [5]


def test_recorded_mcp_call_blocked_without_approval_mode():
    tr = parse_jsonl(lines("codex_recorded_mcp_approval_blocked.jsonl"))
    assert [(c.kind, c.name, c.step, c.line, c.status) for c in tr.calls] == [
        ("tool", "calendar.list_events", 0, 5, BLOCKED)]
    assert tr.calls[0].args == {"from": "2026-11-30", "to": "2026-12-06"}
    sc = score(tr, {"kind": "tool", "accept": ["tool:calendar.list_events"]}, ["tool:calendar.list_events"])
    assert sc["selected"] and sc["first_batch_target"]  # selection is observed even though the call was blocked


def test_recorded_mcp_call_reaches_stub_with_approval_mode():
    raw = lines("codex_recorded_mcp_stub_approved.jsonl")
    assert 'mcp_servers.calendar.default_tools_approval_mode="approve"' in json.loads(raw[0])["cmd"]
    tr = parse_jsonl(raw)
    assert [(c.kind, c.name, c.step, c.line, c.status) for c in tr.calls] == [
        ("tool", "calendar.list_events", 0, 5, "completed")]
    assert "received and accepted" in json.loads(raw[5])["item"]["result"]["content"][0]["text"]


def test_bundled_system_skill_read_is_not_an_installed_skill():
    ev = {"type": "item.completed", "item": {"id": "i1", "type": "command_execution", "exit_code": 0, "status": "completed",
                                             "command": "/bin/zsh -lc 'cat ~/.codex/skills/.system/skill-creator/SKILL.md'"}}
    tr = parse_jsonl([json.dumps(ev)])
    assert [(c.kind, c.name) for c in tr.calls] == [("skill", ".system/skill-creator")]
    sc = score(tr, {"kind": "skill", "accept": ["skill:skill-creator"]}, ["skill:skill-creator"])
    assert not sc["selected"] and sc["not_installed"] == ["skill:.system/skill-creator"]


def test_reconnect_errors_are_retries_not_failures():
    retry = {"type": "error", "message": "Reconnecting... 2/5 (unexpected status 503 Service Unavailable)"}
    done = {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 1}}
    tr = parse_jsonl([json.dumps(retry), json.dumps(retry), json.dumps(done)])
    assert tr.termination == "completed" and tr.error is None and tr.info["reconnects"] == 2
    final = {"type": "error", "message": "unexpected status 401 Unauthorized: Missing bearer or basic authentication"}
    failed = {"type": "turn.failed", "error": {"message": final["message"]}}
    tr = parse_jsonl([json.dumps(retry), json.dumps(final), json.dumps(failed)])
    assert tr.termination == "harness_error" and "401" in tr.error


def test_exposure_from_stub_connection_log(demo_catalog):
    sub = demo_catalog.subset(["tool:calendar.list_events", "tool:weather.get_forecast"])
    done = Trace(termination="completed")
    ex = Runner._exposure(None, done, sub, ["calendar"])
    assert ex["mcp_failed"] == ["weather"] and ex["stub_connected"] == ["calendar"]
    assert "mcp_failed" not in Runner._exposure(None, done, sub, ["calendar", "weather"])
    called = parse_jsonl(lines("codex_recorded_mcp_stub_approved.jsonl"))  # a call proves the connection
    assert Runner._exposure(None, called, sub, ["weather"]).get("mcp_failed") is None
    assert "mcp_failed" not in Runner._exposure(None, done, sub, None)  # no stub servers were started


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
                   ("tool", "github.create_issue", 2, 10, "failed: user cancelled MCP tool call"), ("builtin", "web_search", 3, 12, None)]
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
    assert "skills.bundled.enabled=false" in cmd
    assert 'mcp_servers.github.command="/usr/bin/python3"' in cmd
    assert 'mcp_servers.github.default_tools_approval_mode="approve"' in cmd
    assert cmd[-1] == "Open an issue"
