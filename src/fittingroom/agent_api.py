"""What a custom agent receives: the catalog of skills/tools under test and a run context.

Standard library only, so a custom agent can run in its own Python environment (LangGraph,
OpenAI Agents SDK, ...), which only needs this file importable (the worker arranges that).

Contract (see README "Custom agents"):

    def run(request: str, catalog: AgentCatalog, ctx: RunContext):
        ...  # call your model with catalog.anthropic_tools() / catalog.openai_tools() / ...
        ctx.record_call(name, args, step)   # as calls happen (preferred: survives timeouts)
        return {"termination": "completed"}  # or "turn_limit"; optionally usage / model / cost_usd

or simply return the ordered list of calls: [{"name": ..., "args": {...}, "step": 0}, ...].

Names are resolved by AgentCatalog.resolve():
    load_skill(name=X) / Skill(skill=X) / 'skill:X' / 'skill__X'  -> skill X
    '<server>__<tool>' (function_name) / 'mcp__<server>__<tool>' / 'server.tool' / 'tool:server.tool' -> MCP tool
    anything else -> built-in tool of your agent
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

SKILL_TOOL = "load_skill"
SKILL_TOOL_ALIASES = {"load_skill", "Skill", "skill", "use_skill", "activate_skill"}
DESC_CAP = 1536


def function_name(server: str, tool: str) -> str:
    base = re.sub(r"[^A-Za-z0-9_-]", "_", "%s__%s" % (server, tool))
    if len(base) > 64:
        base = base[:55] + "_" + hashlib.sha1(base.encode()).hexdigest()[:8]
    return base


def claude_mcp_name(server: str, tool: str) -> str:
    norm = lambda s: re.sub(r"[^A-Za-z0-9_-]", "_", s)
    return "mcp__%s__%s" % (norm(server), norm(tool))


def skill_function_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", "skill__" + name)[:64]


class SkillInfo:
    def __init__(self, d: dict):
        self.name = d["name"]; self.description = d.get("description", ""); self.when_to_use = d.get("when_to_use", "")

    @property
    def listing_text(self) -> str:
        return (self.description + (" " + self.when_to_use if self.when_to_use else "")).strip()


class ToolInfo:
    def __init__(self, d: dict):
        self.server = d["server"]; self.name = d["name"]; self.description = d.get("description", "")
        self.input_schema = d.get("inputSchema") or {"type": "object", "properties": {}}

    @property
    def full_name(self) -> str:
        return "%s.%s" % (self.server, self.name)

    @property
    def function_name(self) -> str:
        return function_name(self.server, self.name)


class AgentCatalog:
    """The skills and MCP tools installed for this run, plus helpers to expose them to a model."""

    def __init__(self, data: dict, stubs: Optional[dict] = None):
        self.skills = [SkillInfo(s) for s in data.get("skills", [])]
        self.tools = [ToolInfo(t) for t in data.get("tools", [])]
        self.stubs = stubs or {}
        self._fn = {t.function_name: t.full_name for t in self.tools}
        self._claude = {claude_mcp_name(t.server, t.name): t.full_name for t in self.tools}
        self._full = {t.full_name for t in self.tools}
        self._skill_fn = {skill_function_name(s.name): s.name for s in self.skills}
        self._skills = {s.name for s in self.skills}

    # ---- presenting the catalog to a model
    def skill_listing(self) -> str:
        """Text listing in the style of Claude Code: '- name: description' (descriptions capped at 1,536 chars)."""
        if not self.skills:
            return ""
        lines = ["Available skills (load one with the %s tool when it fits the request):" % SKILL_TOOL]
        lines += ["- %s: %s" % (s.name, s.listing_text[:DESC_CAP]) for s in self.skills]
        return "\n".join(lines)

    def skill_tool(self) -> dict:
        return {"name": SKILL_TOOL, "description": "Load the instructions of one of the available skills by name.",
                "input_schema": {"type": "object", "properties": {"name": {"type": "string", "description": "Skill name"}},
                                 "required": ["name"]}}

    def anthropic_tools(self, include_skill_tool: bool = True) -> List[dict]:
        out = [self.skill_tool()] if (include_skill_tool and self.skills) else []
        out += [{"name": t.function_name, "description": t.description[:4096], "input_schema": t.input_schema} for t in self.tools]
        return out

    def openai_tools(self, include_skill_tool: bool = True) -> List[dict]:
        return [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}
                for t in self.anthropic_tools(include_skill_tool)]

    # ---- executing a call (never runs anything real)
    def call(self, name: str, args: Optional[dict] = None) -> str:
        kind, target = self.resolve(name, args or {})
        if kind == "skill":
            return self.stubs.get("skill_body", "Skill instructions are not installed in this test.").replace("{name}", target)
        tool = target.split(".", 1)[-1]
        return self.stubs.get("tool_result", "Test environment: the call to {tool} was accepted.").replace("{tool}", tool)

    def resolve(self, name: str, args: Optional[dict] = None) -> Tuple[str, str]:
        args = args or {}
        if name in SKILL_TOOL_ALIASES:
            return "skill", str(args.get("name") or args.get("skill") or "").split(":")[-1]
        if name.startswith("skill:"):
            return "skill", name[6:]
        if name.startswith("tool:"):
            return "tool", name[5:]
        if name in self._skill_fn:
            return "skill", self._skill_fn[name]
        if name in self._fn:
            return "tool", self._fn[name]
        if name in self._claude:
            return "tool", self._claude[name]
        if name in self._full:
            return "tool", name
        if name in self._skills:
            return "skill", name
        return "builtin", name


class RunContext:
    """Per-run settings and the event channel back to fittingroom (JSON lines on the real stdout)."""

    def __init__(self, job: dict, out=None):
        self.request = job.get("request", "")
        self.max_steps = int(job.get("max_steps") or 6)
        self.model = job.get("model")
        self.seed = job.get("seed")
        self.options: Dict[str, Any] = job.get("options") or {}
        self._out = out or sys.stdout
        self.recorded = 0
        self.usage: Dict[str, float] = {}
        self.cost_usd: Optional[float] = None
        self.cost_basis: Optional[str] = None
        self.model_resolved: Optional[str] = None

    def emit(self, event: dict) -> None:
        e = dict(event)
        e.setdefault("type", "agent_event")
        self._out.write(json.dumps(e, default=str) + "\n")
        self._out.flush()

    def record_call(self, name: str, args: Optional[dict] = None, step: Optional[int] = None, kind: Optional[str] = None) -> None:
        """Record one tool call the agent made, in order. `step` = model turn that emitted it (0-based)."""
        e = {"type": "tool_call", "name": name, "args": args or {}, "step": self.recorded if step is None else step}
        if kind:
            e["kind"] = kind
        self.emit(e)
        self.recorded += 1

    def add_usage(self, usage: Dict[str, Any], model: Optional[str] = None) -> None:
        for k, v in (usage or {}).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                self.usage[k] = self.usage.get(k, 0) + v
        if model:
            self.model_resolved = model

    def set_cost(self, usd: float, basis: str = "reported by the custom agent") -> None:
        self.cost_usd = float(usd); self.cost_basis = basis
