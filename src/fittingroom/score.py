"""Score one trace against one request. Pure functions; no I/O.

Metrics (all "within the observation window", never answer quality):
  selected            any call in the window is in the request's accepted set      (primary)
  first_batch_target  the first batch of skill/tool calls contains an accepted component; this is
                      decided before any stub content reaches the model (initial routing)
  correct_negative    for negative controls: no installed skill/tool was selected at all

Miss classes, in this order (first that applies):
  other_skill / other_tool        a different skill or MCP tool was selected
  turn_limit_no_component         no skill/tool selected and the run hit the turn limit
  builtin_only                    only built-in tools (Read, Glob, shell, ToolSearch, ...) were used
  no_tool_call                    no tool call at all (the agent answered directly)
"""
from __future__ import annotations

from typing import Iterable, List

from .adapters.base import Call, Trace

MISS_CLASSES = ["other_skill", "other_tool", "turn_limit_no_component", "builtin_only", "no_tool_call"]


def score(trace: Trace, request: dict, installed: Iterable[str]) -> dict:
    installed = set(installed)
    accept = set(request.get("accept") or [])
    comp: List[Call] = [c for c in trace.calls if c.kind in ("skill", "tool")]
    hits = [c for c in comp if c.cid in accept]
    first = min((c.step for c in comp), default=None)
    first_batch = [c for c in comp if c.step == first] if first is not None else []
    out = {
        "selected": bool(hits),
        "first_batch_target": any(c.cid in accept for c in first_batch),
        "evidence_lines": [c.line for c in hits],
        "components": _uniq(c.cid for c in comp),
        "first_batch": _uniq(c.cid for c in first_batch),
        "not_installed": _uniq(c.cid for c in comp if c.cid not in installed),
        "builtins": _uniq(c.name for c in trace.calls if c.kind in ("builtin", "discovery")),
        "n_skill_reads": sum(1 for c in comp if c.kind == "skill"),
    }
    if request.get("kind") == "negative":
        out["correct_negative"] = not comp
        out["selected"] = False
        out["first_batch_target"] = False
    out["miss_class"] = None if out["selected"] else miss_class(trace, comp, accept)
    return out


def miss_class(trace: Trace, comp: List[Call], accept: set) -> str:
    others = [c for c in comp if c.cid not in accept]
    if any(c.kind == "skill" for c in others):
        return "other_skill"
    if any(c.kind == "tool" for c in others):
        return "other_tool"
    if trace.termination == "turn_limit":
        return "turn_limit_no_component"
    if any(c.kind in ("builtin", "discovery") for c in trace.calls):
        return "builtin_only"
    return "no_tool_call"


def _uniq(xs) -> list:
    out = []
    for x in xs:
        if x not in out:
            out.append(x)
    return out
