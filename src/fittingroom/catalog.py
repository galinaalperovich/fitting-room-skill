"""Load skills (SKILL.md folders) and MCP tool definitions into one catalog.

Nothing here executes third-party code: SKILL.md files are parsed as text, and MCP tool
definitions are read from JSON files (see `mcp_snapshot.py` for the opt-in way to obtain them).

Component ids are the unit everything else uses:
  skill:<name>             a skill
  tool:<server>.<tool>     an MCP tool on a server
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

try:
    import yaml
except Exception:  # pragma: no cover - PyYAML is a declared dependency
    yaml = None

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}
NAME_SPEC = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")  # Agent Skills spec: lowercase, digits, hyphens


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


# --------------------------------------------------------------------------- component ids
def skill_id(name: str) -> str:
    return "skill:" + name


def tool_id(server: str, tool: str) -> str:
    return "tool:%s.%s" % (server, tool)


def normalize_component(ref: str) -> str:
    """Turn a user-written reference into a component id.

    Rule (no catalog needed, so it is the same everywhere):
      'skill:x' / 'tool:s.t' are kept; a bare name containing a dot is a tool ('s.t');
      any other bare name is a skill.
    """
    ref = ref.strip()
    if ref.startswith("skill:") or ref.startswith("tool:"):
        return ref
    if ref.startswith("mcp:"):
        return "tool:" + ref[4:]
    if "." in ref:
        return "tool:" + ref
    return "skill:" + ref


def split_component(cid: str) -> Tuple[str, str]:
    kind, _, name = cid.partition(":")
    return kind, name


def claude_mcp_name(server: str, tool: str) -> str:
    """The tool name Claude Code shows the model for an MCP tool: mcp__<server>__<tool>,
    with characters outside [A-Za-z0-9_-] replaced by '_' (as Claude Code normalises them)."""
    norm = lambda s: re.sub(r"[^A-Za-z0-9_-]", "_", s)
    return "mcp__%s__%s" % (norm(server), norm(tool))


def function_name(server: str, tool: str) -> str:
    """Function-calling name used by the custom-agent helpers: <server>__<tool>, API-safe."""
    base = re.sub(r"[^A-Za-z0-9_-]", "_", "%s__%s" % (server, tool))
    if len(base) > 64:
        base = base[:55] + "_" + hashlib.sha1(base.encode()).hexdigest()[:8]
    return base


# --------------------------------------------------------------------------- frontmatter
def parse_frontmatter(text: str) -> Tuple[Optional[dict], str, Optional[str]]:
    """Return (meta, body, error). meta is None when there is no frontmatter block."""
    if not text.startswith("---"):
        return None, text, "no-frontmatter"
    m = re.match(r"---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", text, re.S)
    if not m:
        return None, text, "unterminated-frontmatter"
    raw, body = m.group(1), text[m.end():]
    if yaml is not None:
        try:
            meta = yaml.safe_load(raw)
            if isinstance(meta, dict):
                return meta, body, None
            return {}, body, "frontmatter-not-a-mapping"
        except Exception as ex:
            loose = _loose(raw)
            return loose, body, "yaml-invalid: " + str(ex).splitlines()[0][:120]
    return _loose(raw), body, None


def _loose(raw: str) -> dict:
    d = {}
    for line in raw.splitlines():
        m = re.match(r"^([A-Za-z_][\w\-]*):\s*(.*)$", line)
        if m:
            d[m.group(1)] = m.group(2).strip().strip("\"'")
    return d


# --------------------------------------------------------------------------- data classes
@dataclass
class Skill:
    name: str
    description: str
    when_to_use: str = ""
    path: str = ""                 # SKILL.md path (for audit messages)
    folder: str = ""               # directory name that holds SKILL.md
    body_chars: int = 0
    frontmatter_error: Optional[str] = None
    extra: dict = field(default_factory=dict)  # other frontmatter keys (not copied into stubs)
    policy: dict = field(default_factory=dict)  # who may invoke it (copied into stubs, see POLICY_KEYS)

    @property
    def id(self) -> str:
        return skill_id(self.name)

    @property
    def explicit_only(self) -> bool:
        """True when the skill is set to run only when called by name, so an agent is not meant to pick it on its own."""
        return bool(self.policy.get("disable-model-invocation") is True or self.policy.get("allow_implicit_invocation") is False)

    @property
    def listing_text(self) -> str:
        """description + when_to_use, the text a harness lists next to the name."""
        return (self.description + (" " + self.when_to_use if self.when_to_use else "")).strip()


@dataclass
class Tool:
    server: str
    name: str
    description: str = ""
    input_schema: dict = field(default_factory=lambda: {"type": "object", "properties": {}})

    @property
    def id(self) -> str:
        return tool_id(self.server, self.name)

    def definition(self) -> dict:
        """The MCP `tools/list` entry for this tool."""
        return {"name": self.name, "description": self.description, "inputSchema": self.input_schema}


# --------------------------------------------------------------------------- loading
def find_skill_files(root: str) -> List[str]:
    out = []
    if os.path.isfile(root) and os.path.basename(root) == "SKILL.md":
        return [root]
    for dp, dn, fn in os.walk(root):
        dn[:] = sorted(d for d in dn if d not in SKIP_DIRS)
        if "SKILL.md" in fn:
            out.append(os.path.join(dp, "SKILL.md"))
    return out


# Settings that decide whether the model may pick a skill on its own. They are copied into the stand-ins,
# because dropping them would test a different setup from the one installed:
#   Claude Code frontmatter: disable-model-invocation, user-invocable
#   Codex: agents/openai.yaml next to SKILL.md, policy.allow_implicit_invocation
POLICY_KEYS = ("disable-model-invocation", "user-invocable")


def read_policy(path: str, meta: dict) -> dict:
    pol = {k: meta[k] for k in POLICY_KEYS if k in meta and isinstance(meta[k], bool)}
    oy = os.path.join(os.path.dirname(os.path.abspath(path)), "agents", "openai.yaml")
    if os.path.isfile(oy) and yaml is not None:
        try:
            doc = yaml.safe_load(open(oy, encoding="utf-8", errors="replace")) or {}
            v = (doc.get("policy") or {}).get("allow_implicit_invocation") if isinstance(doc, dict) else None
            if isinstance(v, bool):
                pol["allow_implicit_invocation"] = v
        except Exception:
            pass
    return pol


def read_skill(path: str) -> Skill:
    text = open(path, encoding="utf-8", errors="replace").read()
    meta, body, err = parse_frontmatter(text)
    meta = meta or {}
    folder = os.path.basename(os.path.dirname(os.path.abspath(path)))
    name = meta.get("name")
    name = str(name).strip() if name not in (None, "") else folder
    desc = meta.get("description")
    desc = "" if desc is None else str(desc).strip()
    when = meta.get("when_to_use") or meta.get("when-to-use") or ""
    when = str(when).strip()
    extra = {k: v for k, v in meta.items() if k not in ("name", "description", "when_to_use", "when-to-use")}
    return Skill(name=name, description=desc, when_to_use=when, path=path, folder=folder,
                 body_chars=len(body), frontmatter_error=err, extra=extra, policy=read_policy(path, meta))


def load_skill_files(roots: Iterable[str]) -> List[Skill]:
    """Every SKILL.md under the roots, duplicates included (the audit needs them)."""
    skills = []
    for root in roots:
        for p in find_skill_files(root):
            skills.append(read_skill(p))
    return skills


def installed_skill_roots(harness: str = "all", home: Optional[str] = None, cwd: str = ".") -> List[str]:
    """Folders where a harness keeps the skills you have installed: this project's, your personal ones,
    and (Claude Code) the plugins listed in installed_plugins.json. Only folders that exist are returned."""
    home = home or os.path.expanduser("~")
    roots: List[str] = []
    if harness in ("claude-code", "all"):
        roots += [os.path.join(cwd, ".claude", "skills"), os.path.join(home, ".claude", "skills")]
        try:
            with open(os.path.join(home, ".claude", "plugins", "installed_plugins.json"), encoding="utf-8") as fh:
                for entries in (json.load(fh).get("plugins") or {}).values():
                    for e in entries if isinstance(entries, list) else [entries]:
                        if isinstance(e, dict) and e.get("installPath"):
                            roots.append(os.path.join(e["installPath"], "skills"))
        except Exception:
            pass
    if harness in ("codex", "all"):
        roots += [os.path.join(cwd, ".agents", "skills"), os.path.join(home, ".agents", "skills"),
                  os.path.join(os.environ.get("CODEX_HOME") or os.path.join(home, ".codex"), "skills")]
    out = []
    for r in roots:
        if os.path.isdir(r) and os.path.abspath(r) not in [os.path.abspath(x) for x in out]:
            out.append(r)
    return out


def load_tools(path: str) -> List[Tool]:
    """Read MCP tool definitions. Accepted shapes:
      {"<server>": [ {name, description, inputSchema}, ... ], ...}       (inventory, as in the study)
      [ {"server": s, "name": n, "description": d, "inputSchema": {...}}, ... ]
      {"server": s, "tools": [ ... ]}                                     (one tools/list result)
    """
    data = json.load(open(path, encoding="utf-8"))
    tools: List[Tool] = []

    def mk(server, t):
        schema = t.get("inputSchema") or t.get("input_schema") or t.get("parameters") or {"type": "object", "properties": {}}
        tools.append(Tool(server=str(server), name=str(t["name"]), description=str(t.get("description") or ""), input_schema=schema))

    if isinstance(data, list):
        for t in data:
            mk(t["server"], t)
    elif isinstance(data, dict) and "tools" in data and "server" in data:
        for t in data["tools"]:
            mk(data["server"], t)
    elif isinstance(data, dict):
        for server, ts in data.items():
            if server.startswith("_"):
                continue  # allow "_comment" / "_source" keys
            for t in ts:
                mk(server, t)
    else:
        raise ValueError("unrecognised tool file: %s" % path)
    return tools


def load_mcp_config(path: str) -> Dict[str, dict]:
    """Read a Claude-style MCP config ({"mcpServers": {...}}) or a bare {name: {command,...}} map."""
    data = json.load(open(path, encoding="utf-8"))
    servers = data.get("mcpServers", data) if isinstance(data, dict) else {}
    return {k: v for k, v in servers.items() if isinstance(v, dict)}


# --------------------------------------------------------------------------- catalog
class Catalog:
    """The installed collection under test: unique skills plus MCP tools."""

    def __init__(self, skills: List[Skill], tools: List[Tool], skill_roots=(), tool_files=()):
        self.all_skill_files = list(skills)
        seen: Dict[str, Skill] = {}
        self.duplicate_skills: Dict[str, List[str]] = {}
        for s in skills:  # first occurrence wins, in path order; duplicates are reported by the audit
            if s.name in seen:
                self.duplicate_skills.setdefault(s.name, [seen[s.name].path]).append(s.path)
                continue
            seen[s.name] = s
        self.skills: List[Skill] = sorted(seen.values(), key=lambda s: s.name)
        tseen: Dict[str, Tool] = {}
        self.duplicate_tools: List[str] = []
        for t in tools:
            if t.id in tseen:
                self.duplicate_tools.append(t.id)
                continue
            tseen[t.id] = t
        self.tools: List[Tool] = sorted(tseen.values(), key=lambda t: t.id)
        self.skill_roots = list(skill_roots)
        self.tool_files = list(tool_files)
        self.by_id = {s.id: s for s in self.skills}
        self.by_id.update({t.id: t for t in self.tools})

    @classmethod
    def load(cls, skill_roots: Iterable[str] = (), tool_files: Iterable[str] = ()) -> "Catalog":
        skill_roots, tool_files = list(skill_roots), list(tool_files)
        tools: List[Tool] = []
        for f in tool_files:
            tools += load_tools(f)
        return cls(load_skill_files(skill_roots), tools, skill_roots, tool_files)

    @property
    def ids(self) -> List[str]:
        return [s.id for s in self.skills] + [t.id for t in self.tools]

    def get(self, cid: str):
        return self.by_id.get(cid)

    def servers(self) -> Dict[str, List[Tool]]:
        out: Dict[str, List[Tool]] = {}
        for t in self.tools:
            out.setdefault(t.server, []).append(t)
        return out

    def manifest(self) -> dict:
        """Names and content hashes of everything installed; its sha256 identifies the catalog."""
        items = []
        for s in self.skills:
            it = {"id": s.id, "description_sha256": sha256_text(s.listing_text), "listing_chars": len(s.listing_text)}
            if s.policy:
                it["policy"] = dict(sorted(s.policy.items()))
            items.append(it)
        for t in self.tools:
            items.append({"id": t.id, "definition_sha256": sha256_text(canonical_json(t.definition()))})
        return {"n_skills": len(self.skills), "n_tools": len(self.tools), "items": items,
                "sha256": sha256_text(canonical_json(items))}

    def subset(self, ids: Iterable[str]) -> "Catalog":
        ids = set(ids)
        return Catalog([s for s in self.skills if s.id in ids], [t for t in self.tools if t.id in ids])

    def to_job_dict(self) -> dict:
        """Plain-JSON form handed to custom agents (see adapters/custom.py)."""
        return {"skills": [dict({"name": s.name, "description": s.description, "when_to_use": s.when_to_use},
                                **({"policy": s.policy} if s.policy else {})) for s in self.skills],
                "tools": [{"server": t.server, "name": t.name, "description": t.description, "inputSchema": t.input_schema}
                          for t in self.tools]}
