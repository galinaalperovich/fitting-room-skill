"""Custom-agent adapter: any Python callable that takes (request, catalog[, ctx]).

The callable runs in a subprocess (worker.py) so that timeouts, raw logs and parsing work exactly
as for the CLI harnesses. Events in the raw log:
  {"type": "tool_call", "name": ..., "args": {...}, "step": n[, "kind": ...]}
  {"type": "result", "termination": "completed"|"turn_limit", "usage": {...}, "model": ..., "cost_usd": ...}
  {"type": "error", "message": ...}
  {"type": "agent_event", ...}      anything else the agent wants in the log
"""
from __future__ import annotations

import json
import os
import sys
from typing import List, Optional, Tuple

from ..agent_api import AgentCatalog
from .base import RATE_LIMIT_RE, Adapter, Call, Trace, dense_steps, iter_events

WORKER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "worker.py")
MOCK_AGENT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "mock_agent.py") + ":agent"


def parse_events(lines: List[str], index: Optional[dict] = None) -> Trace:
    resolver = (index or {}).get("resolver") or AgentCatalog({})
    tr = Trace()
    for ln, e in iter_events(lines):
        tr.n_events += 1
        typ = e.get("type")
        if typ == "tool_call":
            name = str(e.get("name") or "")
            args = e.get("args") if isinstance(e.get("args"), dict) else {}
            kind = e.get("kind")
            if kind in ("builtin", "discovery"):
                k, n = kind, name
            else:
                k, n = resolver.resolve(name, args)
                if kind in ("skill", "tool") and k == "builtin":
                    k = kind  # trust an explicit kind for names the catalog does not know
            tr.calls.append(Call(k, n, int(e.get("step") or 0), ln, name, args))
        elif typ == "result":
            term = e.get("termination") or "completed"
            tr.termination = term if term in ("completed", "turn_limit") else "harness_error"
            tr.usage = e.get("usage")
            tr.model_resolved = e.get("model")
            if e.get("cost_usd") is not None:
                tr.cost_usd = float(e["cost_usd"]); tr.cost_basis = e.get("cost_basis") or "reported by the custom agent"
            if e.get("info"):
                tr.info.update(e["info"])
        elif typ == "error":
            msg = "%s: %s" % (e.get("error_type", "error"), e.get("message", ""))
            tr.termination = "api_error" if RATE_LIMIT_RE.search(msg) else "harness_error"
            tr.error = msg[:500]
    dense_steps(tr.calls)
    return tr


class CustomAdapter(Adapter):
    name = "custom"
    layout = None

    def __init__(self, agent: str, python: Optional[str] = None, max_steps: int = 6, model: Optional[str] = None,
                 timeout: int = 300, options: Optional[dict] = None, label: Optional[str] = None, paid: bool = False,
                 seed: int = 0):
        path, _, fn = agent.rpartition(":")
        if path.endswith(".py") or os.sep in path:
            path = os.path.abspath(path)  # runs happen in a temp folder, so pin the path now
            if not os.path.exists(path):
                raise FileNotFoundError(path)
        self.agent = "%s:%s" % (path, fn)
        self.python = python or sys.executable
        self.max_steps = int(max_steps)
        self.model = model
        self.timeout = timeout
        self.options = options or {}
        self.label = label or os.path.splitext(os.path.basename(path))[0].split(".")[-1]
        self.paid = paid
        self.seed = seed

    def config_id(self) -> str:
        return "custom/%s/%s/s%d" % (self.label, self.model or "default", self.max_steps)

    def describe(self) -> dict:
        return {"adapter": self.name, "agent": self.agent, "python": self.python, "model_requested": self.model,
                "turn_cap": self.max_steps, "observation_window": "max_steps=%d (enforced by the agent)" % self.max_steps,
                "timeout_s": self.timeout, "options": self.options, "declared_paid": self.paid,
                "detector": "tool_call events resolved by AgentCatalog.resolve (load_skill -> skill, <server>__<tool> -> MCP tool)"}

    def command(self, request: str, ws: str, cfg: str, mcp_servers: dict, job: dict) -> Tuple[List[str], dict, Optional[str]]:
        os.makedirs(cfg, exist_ok=True)
        jp = os.path.join(cfg, "job.json")
        payload = {"request": request, "catalog": job["catalog"], "stubs": job["stubs"], "max_steps": self.max_steps,
                   "model": self.model, "seed": self.seed, "options": self.options}
        with open(jp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        return [self.python, WORKER, "--agent", self.agent, "--job", jp], {}, None

    def parse(self, lines: List[str], index: dict) -> Trace:
        return parse_events(lines, index)


class MockAdapter(CustomAdapter):
    """A deterministic stand-in agent (word overlap, no model). For dry runs, demos and tests only."""
    name = "mock"

    def __init__(self, **kw):
        kw.setdefault("label", "mock")
        super().__init__(agent=MOCK_AGENT, **kw)

    def config_id(self) -> str:
        return "mock/%s/s%d" % (self.options.get("profile", "default"), self.max_steps)
