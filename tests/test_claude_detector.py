"""Claude Code detector on event streams recorded with Claude Code 2.1.328 (see fixtures/README.md)."""
from conftest import lines

from fittingroom.adapters.base import raw_header_footer, finalize_termination
from fittingroom.adapters.claude_code import ClaudeCodeAdapter, parse_stream
from fittingroom.score import score


def calls(tr):
    return [(c.kind, c.name, c.step, c.line) for c in tr.calls]


def test_skill_call_then_builtins_then_turn_limit():
    tr = parse_stream(lines("claude_skill_turn_limit.jsonl"))
    assert calls(tr) == [("skill", "commit-writer", 0, 6), ("builtin", "Bash", 1, 12), ("builtin", "Glob", 2, 17)]
    assert tr.termination == "turn_limit"
    assert tr.model_resolved == "claude-haiku-5-5" and tr.harness_version == "2.1.328"
    assert {"commit-writer", "pdf-tools"} <= set(tr.exposed["skills"]) and len(tr.exposed["skills"]) == 25
    assert [m["status"] for m in tr.exposed["mcp_servers"]] == ["connected", "connected"]
    assert abs(tr.cost_usd - 0.00301605) < 1e-12
    assert tr.info["api_key_source"] == "none"
    sc = score(tr, {"kind": "skill", "accept": ["skill:commit-writer"]}, ["skill:commit-writer", "skill:pdf-tools"])
    assert sc["selected"] and sc["first_batch_target"] and sc["evidence_lines"] == [6] and sc["miss_class"] is None
    assert sc["builtins"] == ["Bash", "Glob"]


def test_same_stream_scored_for_another_target_is_other_skill():
    tr = parse_stream(lines("claude_skill_turn_limit.jsonl"))
    sc = score(tr, {"kind": "skill", "accept": ["skill:pdf-tools"]}, ["skill:commit-writer", "skill:pdf-tools"])
    assert not sc["selected"] and sc["miss_class"] == "other_skill"


def test_mcp_call_after_toolsearch_and_permission_denial():
    tr = parse_stream(lines("claude_mcp_permission_denied.jsonl"))
    assert calls(tr) == [("discovery", "ToolSearch", 0, 6), ("tool", "weather.get_forecast", 1, 8), ("discovery", "ToolSearch", 2, 15)]
    assert tr.info["permission_denied"] == [{"tool": "mcp__weather__get_forecast", "line": 9}]
    sc = score(tr, {"kind": "tool", "accept": ["tool:weather.get_forecast"]}, ["tool:weather.get_forecast"])
    # ToolSearch is discovery, so the first batch of components is the MCP call itself
    assert sc["selected"] and sc["first_batch_target"] and sc["evidence_lines"] == [8]


def test_mcp_call_with_stub_allowed():
    tr = parse_stream(lines("claude_mcp_stub_allowed.jsonl"))
    assert ("tool", "weather.get_forecast", 1, 8) in calls(tr)
    assert "permission_denied" not in tr.info
    assert tr.termination == "turn_limit"


def test_mcp_names_resolved_through_catalog_index():
    idx = {"claude_mcp": {"mcp__my_server__do_it": "my.server.do_it"}}
    ev = ['{"type":"assistant","message":{"content":[{"type":"tool_use","id":"t1","name":"mcp__my_server__do_it","input":{}}]}}']
    assert parse_stream(ev, idx).calls[0].name == "my.server.do_it"


def test_parallel_calls_share_step_and_plugin_prefix_is_stripped():
    ev = ['{"type":"assistant","message":{"id":"m1","content":[{"type":"tool_use","id":"a","name":"Skill","input":{"skill":"plug:pdf"}}]}}',
          '{"type":"assistant","message":{"id":"m1","content":[{"type":"tool_use","id":"b","name":"Read","input":{}}]}}',
          '{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"a","content":"x"}]}}',
          '{"type":"assistant","message":{"id":"m2","content":[{"type":"tool_use","id":"c","name":"Skill","input":{"skill":"xlsx"}}]}}',
          '{"type":"result","subtype":"success","is_error":false,"total_cost_usd":0.001}']
    tr = parse_stream(ev)
    assert [(c.name, c.step) for c in tr.calls] == [("pdf", 0), ("Read", 0), ("xlsx", 1)]
    assert tr.termination == "completed"


def test_rate_limit_result_is_infrastructure_failure():
    ev = ['{"type":"result","subtype":"error_during_execution","is_error":true,"result":"API Error: 429 rate limit exceeded"}']
    assert parse_stream(ev).termination == "api_error"


def test_no_result_event_and_nonzero_exit_is_harness_error():
    tr = finalize_termination(parse_stream(['{"type":"system","subtype":"init","skills":[]}']),
                              {"returncode": 1, "timed_out": False, "stderr_tail": "boom"})
    assert tr.termination == "harness_error"
    assert finalize_termination(parse_stream([]), {"timed_out": True, "duration_s": 5}).termination == "timeout"


def test_footer_is_read_from_raw_log():
    head, foot = raw_header_footer(lines("claude_skill_turn_limit.jsonl"))
    assert head["cmd"][0].endswith("claude") and "--strict-mcp-config" in head["cmd"]
    assert foot["returncode"] == 1 and foot["timed_out"] is False


def test_command_isolation_flags_and_stub_allow_list():
    a = ClaudeCodeAdapter(model="haiku", max_turns=3, claude_bin="claude")
    cmd, env, stdin = a.command("Merge the PDFs", "/ws", "/cfg", {"weather": {}, "calendar": {}}, {})
    for flag in ("--setting-sources", "--strict-mcp-config", "--no-session-persistence", "--verbose"):
        assert flag in cmd
    assert cmd[cmd.index("--setting-sources") + 1] == "project"
    assert cmd[cmd.index("--max-turns") + 1] == "3"
    assert cmd[cmd.index("--allowedTools") + 1] == "mcp__calendar,mcp__weather"
    assert cmd[cmd.index("--disallowedTools") + 1] == "Bash"
    assert stdin is None and cmd[2] == "Merge the PDFs"
    cmd, _, stdin = a.command("-v is a flag", "/ws", "/cfg", {}, {})
    assert stdin == "-v is a flag" and "-v is a flag" not in cmd and "--mcp-config" not in cmd
