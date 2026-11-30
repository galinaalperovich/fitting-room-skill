"""Runner end to end with the deterministic mock agent: raw logs, resume, fingerprint, spend cap,
paid-adapter refusal, stub MCP server."""
import json
import os
import subprocess
import sys

import pytest
from conftest import DEMO

from fittingroom.adapters import CodexAdapter, CustomAdapter, MockAdapter
from fittingroom.catalog import Catalog
from fittingroom.requests import freeze, normalize_rows, _rows_from_file
from fittingroom.runner import Runner, components_for, filler_order, parse_conditions


@pytest.fixture
def frozen(tmp_path):
    doc = freeze(normalize_rows(_rows_from_file(os.path.join(DEMO, "requests.json"))), "demo")
    p = tmp_path / "requests.frozen.json"
    p.write_text(json.dumps(doc))
    return doc, str(p)


def make(tmp_path, demo_catalog, frozen, out="run", **kw):
    doc, path = frozen
    kw.setdefault("conditions", ["alone", "n6", "full"])
    return Runner(str(tmp_path / out), demo_catalog, doc, path, [MockAdapter(max_steps=4)], log=lambda *a: None, **kw)


def test_conditions_parse_and_nesting(demo_catalog):
    assert parse_conditions("full,20,alone,n5") == ["alone", "n5", "n20", "full"]
    order = filler_order(demo_catalog, 7)
    req = {"target": "skill:pdf-tools"}
    small, big = components_for("n4", req, demo_catalog, order), components_for("n8", req, demo_catalog, order)
    assert small[0] == "skill:pdf-tools" and len(small) == 4 and set(small) <= set(big)
    assert components_for("alone", {"target": None}, demo_catalog, order) is None


def test_run_resume_and_raw_logs(tmp_path, demo_catalog, frozen):
    r = make(tmp_path, demo_catalog, frozen)
    res = r.run()
    assert res["ran"] == 46 and res["infra_failures"] == 0
    runs = [json.loads(l) for l in open(tmp_path / "run" / "runs.jsonl")]
    assert len({x["attempt_id"] for x in runs}) == 46
    for x in runs:
        assert os.path.exists(tmp_path / "run" / x["raw_log"])
        if x["score"]["selected"]:
            ln = x["score"]["evidence_lines"][0]
            line = open(tmp_path / "run" / x["raw_log"]).read().splitlines()[ln - 1]
            assert json.loads(line)["type"] == "tool_call"
    for f in ("plan.json", "requests.frozen.json", "catalog_manifest.json", "catalog.json", "ledger.jsonl"):
        assert os.path.exists(tmp_path / "run" / f)
    assert make(tmp_path, demo_catalog, frozen).run()["ran"] == 0  # resume: nothing left


def test_changed_experiment_refused(tmp_path, demo_catalog, frozen):
    make(tmp_path, demo_catalog, frozen, limit=1).run()
    with pytest.raises(SystemExit, match="different experiment"):
        make(tmp_path, demo_catalog, frozen, seed=1).run()


def test_spend_cap_stops_before_overrun(tmp_path, demo_catalog, frozen):
    agent = tmp_path / "costly.py"
    agent.write_text("def run(r, c, ctx):\n    return {'calls': [('Read', {})], 'cost_usd': 0.3}\n")
    doc, path = frozen
    r = Runner(str(tmp_path / "cap"), demo_catalog, doc, path, [CustomAdapter(agent=str(agent) + ":run", paid=True)], ["full"],
               allow_paid=True, est_override=(0.4, 0.4), max_spend_usd=1.0, parallel=1, log=lambda *a: None)
    res = r.run()
    # runs 1-2 reserve $0.40 each and cost $0.30; after run 3 ($0.90 spent) the next run could pass $1.00
    assert res["ran"] == 3 and res["spent_usd"] == 0.9 and "spend budget" in res["stopped"]
    ledger = [json.loads(l) for l in open(tmp_path / "cap" / "ledger.jsonl")]
    assert [round(x["cumulative_usd"], 2) for x in ledger] == [0.3, 0.6, 0.9]


def test_paid_adapter_needs_opt_in(tmp_path, demo_catalog, frozen):
    doc, path = frozen
    a = CodexAdapter(model="gpt-6-astra", codex_home=str(tmp_path), codex_bin="/nonexistent/codex")
    r = Runner(str(tmp_path / "x"), demo_catalog, doc, path, [a], ["alone"], log=lambda *a: None)
    with pytest.raises(SystemExit, match="allow-paid"):
        r.run()
    r = Runner(str(tmp_path / "x"), demo_catalog, doc, path, [a], ["alone"], allow_paid=True, max_spend_usd=None, log=lambda *a: None)
    with pytest.raises(SystemExit, match="spend budget"):
        r.run()
    assert not os.path.exists(tmp_path / "x")  # refused before anything was written


def test_dry_run_estimate(tmp_path, demo_catalog, frozen):
    doc, path = frozen
    a = CodexAdapter(model="gpt-6-astra", codex_home=str(tmp_path), codex_bin="codex")
    e = Runner(str(tmp_path / "y"), demo_catalog, doc, path, [a], ["alone", "full"], log=lambda *a: None).estimate()
    assert e["runs"] == 14 + 16 and e["paid_configs"] == ["codex/gpt-6-astra/medium"]
    lo, hi = e["usd_total"]
    assert 0.19 * 30 * 0.99 <= lo <= hi <= 0.6 * 30
    assert not os.path.exists(tmp_path / "y")


def test_stub_server_and_snapshot(tmp_path):
    from fittingroom.mcp_snapshot import snapshot
    from fittingroom.workspace import STUB_SERVER
    tools = [{"name": "get_forecast", "description": "d", "inputSchema": {"type": "object", "properties": {}}}]
    tp = tmp_path / "t.json"; tp.write_text(json.dumps(tools))
    log = tmp_path / "calls.jsonl"
    res = snapshot({"weather": {"command": sys.executable, "args": ["-I", STUB_SERVER, "weather", str(tp), str(log)]},
                    "remote": {"url": "https://example.invalid/mcp"}})
    assert res["tools"]["weather"] == tools and res["skipped_non_stdio"] == ["remote"]
    msgs = "\n".join(json.dumps(m) for m in [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_forecast", "arguments": {"city": "Prague"}}}]) + "\n"
    out = subprocess.run([sys.executable, "-I", STUB_SERVER, "weather", str(tp), str(log)], input=msgs, capture_output=True, text=True, timeout=30).stdout
    reply = json.loads(out.splitlines()[-1])["result"]["content"][0]["text"]
    assert "get_forecast was received" in reply and "short sentence" not in reply
    assert json.loads(log.read_text().splitlines()[-1])["arguments"] == {"city": "Prague"}


def test_stub_server_logs_tools_list(tmp_path, demo_catalog):
    from fittingroom.workspace import read_server_connections, write_mcp
    cfg = str(tmp_path / "cfg")
    servers = write_mcp(cfg, demo_catalog.subset(["tool:weather.get_forecast"]).tools, "stub")
    assert read_server_connections(cfg) == []
    msgs = "\n".join(json.dumps(m) for m in [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]) + "\n"
    c = servers["weather"]
    subprocess.run([c["command"]] + c["args"], input=msgs, capture_output=True, text=True, timeout=30)
    assert read_server_connections(cfg) == ["weather"]
