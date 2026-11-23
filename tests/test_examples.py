"""The example custom agents, driven by scripted fake clients (no network, no API key)."""
import importlib.util
import io
import json
import os
from types import SimpleNamespace as NS

import pytest
from conftest import ROOT

from fittingroom.agent_api import AgentCatalog, RunContext


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "examples", name + ".py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def ctx(**kw):
    out = io.StringIO()
    c = RunContext(dict({"request": "r", "max_steps": 4, "model": "claude-haiku-5-5"}, **kw), out=out)
    return c, out


def events(out):
    return [json.loads(l) for l in out.getvalue().splitlines()]


class FakeAnthropic:
    def __init__(self, script):
        self.script = list(script); self.requests = []
        self.messages = self

    def create(self, **kw):
        self.requests.append(kw)
        content, stop = self.script.pop(0)
        return NS(content=content, stop_reason=stop, model="claude-haiku-5-5",
                  usage=NS(input_tokens=100, output_tokens=20, cache_creation_input_tokens=0, cache_read_input_tokens=50))


def test_anthropic_loop_records_calls_and_stops(demo_catalog):
    m = load("anthropic_agent")
    cat = AgentCatalog(demo_catalog.to_job_dict(), {"skill_body": "stub {name}", "tool_result": "ok {tool}"})
    client = FakeAnthropic([
        ([NS(type="thinking"), NS(type="tool_use", id="a", name="load_skill", input={"name": "pdf-tools"}),
          NS(type="tool_use", id="b", name="weather__get_forecast", input={"city": "Prague"})], "tool_use"),
        ([NS(type="text", text="done")], "end_turn")])
    c, out = ctx()
    res = m.run("Combine two documents", cat, c, client=client)
    ev = events(out)
    assert [(e["name"], e["step"]) for e in ev] == [("load_skill", 0), ("weather__get_forecast", 0)]
    assert res["termination"] == "completed"
    assert c.usage["input_tokens"] == 200 and c.model_resolved == "claude-haiku-5-5"
    second = client.requests[1]["messages"]
    assert second[-1]["role"] == "user" and len(second[-1]["content"]) == 2  # both results in one message
    assert second[-1]["content"][0]["content"] == "stub pdf-tools"
    assert "pdf-tools" in client.requests[0]["system"]


def test_anthropic_loop_turn_limit(demo_catalog):
    m = load("anthropic_agent")
    cat = AgentCatalog(demo_catalog.to_job_dict())
    loop = ([NS(type="tool_use", id="x", name="Read", input={})], "tool_use")
    c, out = ctx(max_steps=2)
    assert m.run("r", cat, c, client=FakeAnthropic([loop, loop]))["termination"] == "turn_limit"


class FakeOpenAI:
    def __init__(self, script):
        self.script = list(script)
        self.chat = NS(completions=self)

    def create(self, **kw):
        tool_calls = self.script.pop(0)
        msg = NS(content=None, tool_calls=[NS(id="c%d" % i, function=NS(name=n, arguments=json.dumps(a))) for i, (n, a) in enumerate(tool_calls)] or None)
        return NS(choices=[NS(message=msg, finish_reason="tool_calls" if tool_calls else "stop")], model="m-1",
                  usage=NS(prompt_tokens=100, completion_tokens=5, prompt_tokens_details=NS(cached_tokens=80)))


def test_openai_loop(demo_catalog):
    m = load("openai_agent")
    cat = AgentCatalog(demo_catalog.to_job_dict())
    c, out = ctx(model="m-1")
    res = m.run("r", cat, c, client=FakeOpenAI([[("calendar__create_event", {"title": "x"})], []]))
    assert [(e["name"], e["args"]) for e in events(out)] == [("calendar__create_event", {"title": "x"})]
    assert res["termination"] == "completed" and c.usage == {"input_tokens": 200, "cached_input_tokens": 160, "output_tokens": 10}


def test_langgraph_capture_with_scripted_model(demo_catalog):
    pytest.importorskip("langgraph")
    from langchain_core.messages import AIMessage
    m = load("langgraph_agent")

    class Scripted:
        def __init__(self, msgs):
            self.msgs = list(msgs)

        def bind_tools(self, tools):
            self.tool_names = [t.name for t in tools]
            return self

        def invoke(self, messages):
            return self.msgs.pop(0)

    model = Scripted([
        AIMessage(content="", tool_calls=[{"name": "load_skill", "args": {"name": "sql-optimizer"}, "id": "1"},
                                          {"name": "Read", "args": {}, "id": "2"}],
                  usage_metadata={"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}),
        AIMessage(content="", tool_calls=[{"name": "github__search_code", "args": {"query": "q"}, "id": "3"}]),
        AIMessage(content="done")])
    cat = AgentCatalog(demo_catalog.to_job_dict())
    c, out = ctx(max_steps=5)
    res = m.run("Speed up this query", cat, c, model=model)
    assert res["termination"] == "completed"
    assert [(e["name"], e["step"]) for e in events(out)] == [("load_skill", 0), ("Read", 0), ("github__search_code", 1)]
    assert "load_skill" in model.tool_names and "weather__get_forecast" in model.tool_names
    assert c.usage["input_tokens"] == 10


def test_langgraph_recursion_limit_is_turn_limit(demo_catalog):
    pytest.importorskip("langgraph")
    from langchain_core.messages import AIMessage
    m = load("langgraph_agent")

    class Loop:
        def bind_tools(self, tools):
            return self

        def invoke(self, messages):
            return AIMessage(content="", tool_calls=[{"name": "load_skill", "args": {"name": "pdf-tools"}, "id": str(len(messages))}])

    c, out = ctx(max_steps=2)
    assert m.run("r", AgentCatalog(demo_catalog.to_job_dict()), c, model=Loop())["termination"] == "turn_limit"
    assert len(events(out)) >= 2
