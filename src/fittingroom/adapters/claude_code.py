"""Claude Code adapter: `claude -p ... --output-format stream-json --verbose` in an isolated folder.

Detection rules (see tests/test_claude_detector.py for recorded streams):
  * skill selection = an assistant `tool_use` block named `Skill`; the skill is input["skill"]
    (a 'plugin:name' prefix is stripped). This is an invocation attempt; loading is not checked.
  * MCP call        = a `tool_use` named mcp__<server>__<tool>, mapped back to 'server.tool'
  * discovery       = `ToolSearch` (Claude Code's deferred-tool search)
  * everything else = built-in tool
  * step            = number of `user` events carrying tool results seen before the call, so all
                      tool_use blocks the model emitted before any result came back are step 0
  * termination     = the `result` event's subtype: success -> completed, error_max_turns -> turn_limit
  * exposure        = the `system/init` event's skills, tools and mcp_servers (status per server)
Isolation flags: --setting-sources project (no user settings, skills, plugins or CLAUDE.md from your
home folder), --strict-mcp-config (only the stub servers), --no-session-persistence.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from typing import List, Optional, Tuple

from ..catalog import claude_mcp_name
from .base import RATE_LIMIT_RE, Adapter, Call, Trace, clean_environment, dense_steps, iter_events

SKILL_FILE = re.compile(r"skills/([^/\\]+)/SKILL\.md$")

DISCOVERY = {"ToolSearch"}


def build_index(catalog) -> dict:
    return {"claude_mcp": {claude_mcp_name(t.server, t.name): "%s.%s" % (t.server, t.name) for t in catalog.tools}}


def parse_stream(lines: List[str], index: Optional[dict] = None) -> Trace:
    index = index or {}
    mcp_map = index.get("claude_mcp", {})
    tr = Trace()
    results_seen = 0
    seen_ids = set()
    for ln, e in iter_events(lines):
        tr.n_events += 1
        typ = e.get("type")
        if typ == "system" and e.get("subtype") == "init":
            skills = e.get("skills")
            if isinstance(skills, list):
                skills = [s if isinstance(s, str) else str(s.get("name", s)) for s in skills]
            tr.exposed = {"skills": skills, "tools": e.get("tools"),
                          "mcp_servers": [{"name": m.get("name"), "status": m.get("status")} for m in e.get("mcp_servers") or []],
                          "line": ln}
            tr.model_resolved = e.get("model") or tr.model_resolved
            tr.harness_version = e.get("claude_code_version") or tr.harness_version
            tr.info["api_key_source"] = e.get("apiKeySource")
            tr.info["permission_mode"] = e.get("permissionMode")
            mp = e.get("memory_paths") or {}
            if isinstance(mp, dict) and mp.get("auto"):
                tr.info["memory_path"] = mp["auto"]
        elif typ == "system" and e.get("subtype") == "permission_denied":
            tr.info.setdefault("permission_denied", []).append({"tool": e.get("tool_name"), "line": ln})
        elif typ == "assistant":
            msg = e.get("message") or {}
            tr.model_resolved = tr.model_resolved or msg.get("model")
            sub = e.get("parent_tool_use_id") is not None
            for b in msg.get("content") or []:
                if not isinstance(b, dict) or b.get("type") != "tool_use":
                    continue
                if b.get("id") and b["id"] in seen_ids:
                    continue  # the same block can be repeated across partial messages
                seen_ids.add(b.get("id"))
                name = b.get("name") or ""
                args = b.get("input") if isinstance(b.get("input"), dict) else {}
                if name == "Skill":
                    sk = str(args.get("skill") or args.get("name") or args.get("command") or "").split(":")[-1].lstrip("/")
                    tr.calls.append(Call("skill", sk, results_seen, ln, name, args, subagent=sub))
                elif name.startswith("mcp__"):
                    full = mcp_map.get(name)
                    if not full:
                        parts = name.split("__", 2)
                        full = "%s.%s" % (parts[1], parts[2]) if len(parts) == 3 else name
                    tr.calls.append(Call("tool", full, results_seen, ln, name, args, subagent=sub))
                elif name in DISCOVERY:
                    tr.calls.append(Call("discovery", name, results_seen, ln, name, args, subagent=sub))
                else:
                    if name == "Read":  # opened a skill's file directly: recorded, never counted as selecting the skill
                        m = SKILL_FILE.search(str(args.get("file_path") or ""))
                        if m and m.group(1) not in tr.info.setdefault("skill_files_read", []):
                            tr.info["skill_files_read"].append(m.group(1))
                    tr.calls.append(Call("builtin", name, results_seen, ln, name, args, subagent=sub))
        elif typ == "user":
            content = (e.get("message") or {}).get("content")
            if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
                results_seen += 1
        elif typ == "result":
            sub = e.get("subtype")
            tr.info["num_turns"] = e.get("num_turns")
            tr.info["result_line"] = ln
            tr.cost_usd = e.get("total_cost_usd")
            tr.cost_basis = "claude-code total_cost_usd (list-price estimate; not billed per token on a Claude plan)"
            tr.usage = e.get("usage")
            mu = e.get("modelUsage")
            if isinstance(mu, dict) and mu:
                tr.info["models_used"] = sorted(mu)
            text = str(e.get("result") or "") + " " + str(e.get("error") or "")
            if sub == "success" and not e.get("is_error"):
                tr.termination = "completed"
            elif sub == "error_max_turns":
                tr.termination = "turn_limit"
            elif RATE_LIMIT_RE.search(text):
                tr.termination = "api_error"; tr.error = text.strip()[:300]
            else:
                tr.termination = "harness_error"; tr.error = ("%s %s" % (sub, text.strip()))[:300]
    dense_steps(tr.calls)
    return tr


class ClaudeCodeAdapter(Adapter):
    name = "claude-code"
    layout = "claude"
    paid = False  # on a Claude plan; with ANTHROPIC_API_KEY set it bills the key (see api_key_source in runs)

    def __init__(self, model: Optional[str] = None, max_turns: int = 8, disallowed_tools: str = "Bash",
                 claude_bin: Optional[str] = None, timeout: int = 300, extra_args: Optional[List[str]] = None,
                 allow_stub_mcp: bool = True, listing_budget_chars: Optional[int] = None, isolate_config: Optional[bool] = None,
                 turns_by_kind: Optional[dict] = None, clean_env: bool = True, effort: Optional[str] = None):
        self.model = model
        self.max_turns = int(max_turns)
        self.disallowed = disallowed_tools
        self.bin = claude_bin or shutil.which("claude") or "claude"
        self.timeout = timeout
        self.extra = list(extra_args or [])
        self.allow_stub_mcp = allow_stub_mcp
        self.listing_budget_chars = listing_budget_chars
        self.turns_by_kind = dict(turns_by_kind or {})
        # Start Claude Code with a plain-terminal environment (see base.clean_environment). False: inherit the caller's.
        self.clean_env = bool(clean_env)
        self.effort = effort
        # A separate config folder is not signed in, so it needs a token in the environment
        # (CLAUDE_CODE_OAUTH_TOKEN from `claude setup-token`). Without one, runs share your real config.
        self.isolate = bool(os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")) if isolate_config is None else bool(isolate_config)

    def _env(self) -> dict:
        env = {"DISABLE_AUTOUPDATER": "1"}  # one Claude Code version for the whole run set
        if self.listing_budget_chars:
            env["SLASH_COMMAND_TOOL_CHAR_BUDGET"] = str(self.listing_budget_chars)
        return env

    def base_env(self) -> Optional[dict]:
        return clean_environment() if self.clean_env else None

    @staticmethod
    def usage_record() -> dict:
        """Your `skillUsage` record (read only): Claude Code uses it to decide which descriptions survive a capped listing."""
        try:
            with open(os.path.expanduser("~/.claude.json"), encoding="utf-8") as fh:
                return json.load(fh).get("skillUsage") or {}
        except Exception:
            return {}

    def _config_dir(self, cfg: str) -> str:
        """A throwaway Claude Code config folder holding only a copy of your usage record, so a run
        sees the listing you would see and cannot add to your real record."""
        d = os.path.join(cfg, "claude-config")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, ".claude.json"), "w", encoding="utf-8") as fh:
            json.dump({"skillUsage": self.usage_record(), "hasCompletedOnboarding": True}, fh)
        return d

    def capture_command(self, request: str, ws: str, cfg: str, port: int):
        """The run command pointed at a local stand-in for the model API (see listing.py)."""
        cmd, env, stdin = self.command(request, ws, cfg, {}, {})
        env = dict(env, ANTHROPIC_BASE_URL="http://127.0.0.1:%d" % port, ANTHROPIC_API_KEY="sk-ant-capture-dummy",
                   CLAUDE_CONFIG_DIR=self._config_dir(cfg))
        env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
        return cmd, env, stdin

    def config_id(self) -> str:
        tail = "/effort-%s" % self.effort if self.effort else ""
        if self.turns_by_kind:
            return "claude-code/%s/t%s%s" % (self.model or "default", "-".join(str(v) for _, v in sorted(self.turns_by_kind.items())), tail)
        return "claude-code/%s/t%d%s" % (self.model or "default", self.max_turns, tail)

    def version(self) -> Optional[str]:
        try:
            out = subprocess.run([self.bin, "--version"], capture_output=True, text=True, timeout=30).stdout.strip()
            return out or None
        except Exception:
            return None

    def describe(self) -> dict:
        return {"adapter": self.name, "model_requested": self.model, "turn_cap": self.max_turns,
                "observation_window": ("--max-turns " + ", ".join("%d (%s requests)" % (v, k) for k, v in sorted(self.turns_by_kind.items())))
                if self.turns_by_kind else "--max-turns %d" % self.max_turns, "disallowed_tools": self.disallowed,
                "timeout_s": self.timeout, "skill_layout": ".claude/skills/<name>/SKILL.md",
                "detector": "Skill tool_use = skill invocation attempt; mcp__<server>__<tool> tool_use = MCP call",
                "stub_mcp_allowed": self.allow_stub_mcp, "extra_args": self.extra,
                "environment": "plain-terminal variables only" if self.clean_env else "inherited from the caller",
                "effort": self.effort or "harness default",
                "listing_budget": ("%d characters (SLASH_COMMAND_TOOL_CHAR_BUDGET)" % self.listing_budget_chars) if self.listing_budget_chars else "harness default",
                "usage_record": "a copy of yours, per run (your record is not changed)" if self.isolate
                                else "your real record, shared (picks during the test add to it)"}

    def command(self, request: str, ws: str, cfg: str, mcp_servers: dict, job: dict) -> Tuple[List[str], dict, Optional[str]]:
        cmd = [self.bin, "-p"]
        stdin = None
        if request.startswith("-"):
            stdin = request  # a leading '-' would be read as an option; send the prompt on stdin instead
        else:
            cmd.append(request)
        cmd += ["--output-format", "stream-json", "--verbose", "--setting-sources", "project", "--strict-mcp-config",
                "--no-session-persistence", "--max-turns", str(self.turns_by_kind.get((job or {}).get("kind"), self.max_turns))]
        if self.model:
            cmd += ["--model", self.model]
        if self.effort:
            cmd += ["--effort", self.effort]
        if mcp_servers:
            cmd += ["--mcp-config", os.path.join(cfg, "mcp.json")]
            if self.allow_stub_mcp:
                # Headless runs deny MCP calls that are not allowed, and the agent then sees a permission
                # denial instead of the stub result. The stub servers run no real tool, so allow them.
                cmd += ["--allowedTools", ",".join("mcp__" + s for s in sorted(mcp_servers))]
        if self.disallowed:
            cmd += ["--disallowedTools", self.disallowed]
        cmd += self.extra
        env = self._env()
        if self.isolate and os.path.isdir(cfg):
            env["CLAUDE_CONFIG_DIR"] = self._config_dir(cfg)
        return cmd, env, stdin

    def parse(self, lines: List[str], index: dict) -> Trace:
        return parse_stream(lines, index)

    def cleanup(self, trace: Trace) -> None:
        """Claude Code creates ~/.claude/projects/<folder>/memory for every new working folder, and a
        subagents/*.meta.json file when the agent starts a subagent. Remove that folder again, but only
        if it is one of Fitting Room's temporary folders and holds nothing else."""
        mp = trace.info.get("memory_path")
        if not mp:
            return
        proj = os.path.dirname(os.path.expanduser(mp).rstrip("/"))
        root = os.path.expanduser("~/.claude/projects")
        if os.path.dirname(proj) != root or "fittingroom-" not in os.path.basename(proj) or not os.path.isdir(proj):
            return
        for dp, dn, fn in os.walk(proj):
            if any(not (os.path.basename(dp) == "subagents" and f.endswith(".meta.json")) for f in fn):
                return
        shutil.rmtree(proj, ignore_errors=True)
