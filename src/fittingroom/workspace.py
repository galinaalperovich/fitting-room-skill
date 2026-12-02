"""Build the throwaway folder one run happens in.

Layout of a run's temp root:
  ws/                         the agent's working directory (nothing else in it)
    .claude/skills/<name>/SKILL.md     (Claude Code)
    .agents/skills/<name>/SKILL.md     (Codex)
  cfg/                        outside the working directory, so file tools cannot see it
    mcp.json                  Claude-style MCP config pointing at the stub server
    tools/<server>.json       real definitions served by the stub
    calls.jsonl               what the stub servers received
    connections.jsonl         which stub servers served tools/list (i.e. the harness connected)
    tool_result.txt           the stub result text

Each SKILL.md keeps the original name, description and when_to_use; the body is replaced by a
one-line stub, so no third-party instructions or scripts are present. (Adapted from the study's build.py.)
"""
from __future__ import annotations

import json
import os
import random
import re
import sys
from typing import Dict, List

import yaml

from .catalog import POLICY_KEYS, Skill, Tool, sha256_text

STUB_SKILL_BODIES = {
    # default: does not tell the agent to stop
    "neutral": ("This is a placeholder for the '{name}' skill in a selection test; its real instructions are not "
                "installed. Continue with the request using your general abilities."),
    # the study's text, for reproducing it; it ends most episodes after the first selection
    "terminal": "The instructions for this skill are omitted in this test. Reply with one short sentence.",
    # the published study's final settings: its skill text, and "Done." for tools
    "closet-study": "The instructions for this skill are omitted in this test. Reply with one short sentence.",
}
STUB_TOOL_RESULTS = {
    "neutral": ("Test environment: the call to {tool} was received and accepted. "
                "No real action was taken and no data is available."),
    "terminal": "Stub result: this tool is disabled in a test. Reply with one short sentence.",
    "closet-study": "Done.",
}
STUB_SERVER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stub_mcp_server.py")
SAFE_SERVER = re.compile(r"^[A-Za-z0-9_-]+$")


def stub_texts(style: str) -> Dict[str, str]:
    if style not in STUB_SKILL_BODIES:
        raise ValueError("stub style must be one of %s" % sorted(STUB_SKILL_BODIES))
    s, t = STUB_SKILL_BODIES[style], STUB_TOOL_RESULTS[style]
    return {"style": style, "skill_body": s, "tool_result": t,
            "skill_body_sha256": sha256_text(s), "tool_result_sha256": sha256_text(t)}


def skill_md(skill: Skill, body_template: str) -> str:
    fm = {"name": skill.name, "description": skill.description}
    if skill.when_to_use:
        fm["when_to_use"] = skill.when_to_use
    for k in POLICY_KEYS:  # who may invoke it: part of the setup under test, so it is kept
        if k in skill.policy:
            fm[k] = skill.policy[k]
    head = yaml.safe_dump(fm, allow_unicode=True, width=10 ** 6, sort_keys=False)
    return "---\n" + head + "---\n\n" + body_template.replace("{name}", skill.name) + "\n"


def write_skills(ws: str, skills: List[Skill], layout: str, body_template: str) -> List[str]:
    base = {"claude": os.path.join(ws, ".claude", "skills"), "codex": os.path.join(ws, ".agents", "skills")}[layout]
    written = []
    # Write in a shuffled order (the same for the same set of names). Claude Code's file search lists files by
    # modification time, so a fixed order, such as the tested skills first, would show them first to an agent
    # that looks around the folder.
    skills = sorted(skills, key=lambda s: s.name)
    random.Random(sha256_text("\n".join(s.name for s in skills))).shuffle(skills)
    for s in skills:
        if "/" in s.name or "\\" in s.name or s.name in ("", ".", ".."):
            continue  # not a safe folder name; the audit reports it
        d = os.path.join(base, s.name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "SKILL.md"), "w", encoding="utf-8") as fh:
            fh.write(skill_md(s, body_template))
        if "allow_implicit_invocation" in s.policy:  # Codex reads this file next to SKILL.md
            os.makedirs(os.path.join(d, "agents"), exist_ok=True)
            with open(os.path.join(d, "agents", "openai.yaml"), "w", encoding="utf-8") as fh:
                yaml.safe_dump({"policy": {"allow_implicit_invocation": s.policy["allow_implicit_invocation"]}}, fh, sort_keys=False)
        written.append(s.name)
    return written


def write_mcp(cfg: str, tools: List[Tool], tool_result: str, python: str = sys.executable) -> Dict[str, dict]:
    """Write stub-server configs. Returns {server: {"command", "args"}} (empty if no tools)."""
    by_server: Dict[str, List[Tool]] = {}
    for t in tools:
        by_server.setdefault(t.server, []).append(t)
    if not by_server:
        return {}
    os.makedirs(os.path.join(cfg, "tools"), exist_ok=True)
    result_file = os.path.join(cfg, "tool_result.txt")
    with open(result_file, "w", encoding="utf-8") as fh:
        fh.write(tool_result)
    calls = os.path.join(cfg, "calls.jsonl")
    conns = os.path.join(cfg, "connections.jsonl")
    servers = {}
    for server, ts in sorted(by_server.items()):
        if not SAFE_SERVER.match(server):
            raise ValueError("MCP server name %r: use letters, digits, '_' or '-' (Codex -c keys cannot quote it)" % server)
        p = os.path.join(cfg, "tools", server + ".json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump([t.definition() for t in ts], fh)
        servers[server] = {"command": python, "args": ["-I", STUB_SERVER, server, p, calls, result_file, conns]}
    with open(os.path.join(cfg, "mcp.json"), "w", encoding="utf-8") as fh:
        json.dump({"mcpServers": servers}, fh, indent=1)
    return servers


def read_server_calls(cfg: str, name: str = "calls.jsonl") -> List[dict]:
    p = os.path.join(cfg, name)
    if not os.path.exists(p):
        return []
    out = []
    for line in open(p, encoding="utf-8"):
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    return out


def read_server_connections(cfg: str) -> List[str]:
    """Stub servers that served tools/list during the run, sorted."""
    return sorted({c.get("server") for c in read_server_calls(cfg, "connections.jsonl") if c.get("server")})
