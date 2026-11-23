"""Custom-agent adapter: name resolution, the worker subprocess, raw logs, timeouts, redaction."""
import json
import os
import sys
import textwrap

from fittingroom.adapters import build_index
from fittingroom.adapters.base import read_raw, run_logged
from fittingroom.adapters.custom import CustomAdapter, parse_events
from fittingroom.agent_api import AgentCatalog
from fittingroom.score import score


def test_resolution_rules(demo_catalog):
    r = AgentCatalog(demo_catalog.to_job_dict())
    assert r.resolve("load_skill", {"name": "pdf-tools"}) == ("skill", "pdf-tools")
    assert r.resolve("Skill", {"skill": "plugin:pdf-tools"}) == ("skill", "pdf-tools")
    assert r.resolve("skill__regex-helper") == ("skill", "regex-helper")
    assert r.resolve("github__create_issue") == ("tool", "github.create_issue")
    assert r.resolve("mcp__weather__get_forecast") == ("tool", "weather.get_forecast")
    assert r.resolve("calendar.list_events") == ("tool", "calendar.list_events")
    assert r.resolve("tool:x.y") == ("tool", "x.y")
    assert r.resolve("Read") == ("builtin", "Read")
    assert "Test environment" in r.call("github__create_issue", {})
    assert len(r.anthropic_tools()) == 1 + len(demo_catalog.tools)
    assert r.openai_tools()[1]["function"]["name"] == "calendar__create_event"


def test_parse_events(demo_catalog):
    idx = build_index(demo_catalog)
    ev = ['{"type":"tool_call","name":"Read","args":{},"step":0}',
          '{"type":"tool_call","name":"load_skill","args":{"name":"sql-optimizer"},"step":1}',
          '{"type":"tool_call","name":"weather__get_forecast","args":{"city":"Prague"},"step":1}',
          '{"type":"result","termination":"turn_limit","usage":{"input_tokens":10},"model":"m","cost_usd":0.5}']
    tr = parse_events(ev, idx)
    assert [(c.kind, c.name, c.step, c.line) for c in tr.calls] == [
        ("builtin", "Read", 0, 1), ("skill", "sql-optimizer", 1, 2), ("tool", "weather.get_forecast", 1, 3)]
    assert tr.termination == "turn_limit" and tr.cost_usd == 0.5
    sc = score(tr, {"kind": "tool", "accept": ["tool:weather.get_forecast"]}, demo_catalog.ids)
    assert sc["selected"] and sc["first_batch_target"]  # the first component batch (step 1) holds both


def _agent(tmp_path, body):
    p = tmp_path / "agent.py"
    p.write_text(textwrap.dedent(body))
    return str(p)


def _run(adapter, tmp_path, catalog, request="hi"):
    ws, cfg = tmp_path / "ws", tmp_path / "cfg"
    ws.mkdir(exist_ok=True); cfg.mkdir(exist_ok=True)
    cmd, env, stdin = adapter.command(request, str(ws), str(cfg), {}, {"catalog": catalog.to_job_dict(), "stubs": {}})
    raw = str(tmp_path / "raw.jsonl")
    foot = run_logged(cmd, str(ws), raw, env, stdin, timeout=adapter.timeout)
    return read_raw(raw), foot


def test_worker_end_to_end_with_returned_calls_and_stray_prints(tmp_path, demo_catalog):
    spec = _agent(tmp_path, """
        def run(request, catalog):
            print("agent chatter on stdout must not reach the event stream")
            return [("load_skill", {"name": "regex-helper"}), {"name": "Read", "args": {"file_path": "x"}}]
    """) + ":run"
    a = CustomAdapter(agent=spec, timeout=60)
    lines_, foot = _run(a, tmp_path, demo_catalog)
    assert foot["returncode"] == 0
    assert not any("chatter" in l for l in lines_[1:-1])
    tr = a.parse(lines_, build_index(demo_catalog))
    assert [(c.kind, c.name, c.step) for c in tr.calls] == [("skill", "regex-helper", 0), ("builtin", "Read", 1)]
    assert tr.termination == "completed"


def test_worker_error_and_timeout(tmp_path, demo_catalog):
    a = CustomAdapter(agent=_agent(tmp_path, "def run(r, c, ctx):\n    raise RuntimeError('429 Too Many Requests')\n") + ":run", timeout=60)
    tr = a.parse(_run(a, tmp_path, demo_catalog)[0], build_index(demo_catalog))
    assert tr.termination == "api_error" and "429" in tr.error
    slow = CustomAdapter(agent=_agent(tmp_path, """
        import time
        def run(r, c, ctx):
            ctx.record_call("load_skill", {"name": "pdf-tools"}, step=0)
            time.sleep(30)
    """) + ":run", timeout=3)
    lines_, foot = _run(slow, tmp_path, demo_catalog)
    assert foot["timed_out"]
    tr = slow.parse(lines_, build_index(demo_catalog))
    assert [c.name for c in tr.calls] == ["pdf-tools"]  # partial output survives the timeout


def test_raw_log_redacts_credentials(tmp_path):
    raw = str(tmp_path / "r.jsonl")
    key = "sk-ant-" + "a1B2" * 10
    run_logged([sys.executable, "-c", "print('{\"type\":\"x\",\"k\":\"%s\"}')" % key], str(tmp_path), raw, timeout=30)
    text = open(raw).read()
    assert key not in text and "[REDACTED]" in text
    assert text.count("[REDACTED]") == 2  # once in the recorded command, once in the output
