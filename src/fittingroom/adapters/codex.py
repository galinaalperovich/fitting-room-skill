"""Codex CLI adapter: `codex exec --json --ephemeral --skip-git-repo-check -s read-only ...`.

Codex is billed per token on an API key, so this adapter is opt-in (--allow-paid) and every run's
cost is computed from the reported usage and checked against a hard cap before the next run starts.

Detection rules (see tests/test_codex_detector.py; checked on recorded Codex 0.160.0 runs):
  * skill selection = a `command_execution` item whose command reads skills/<name>/SKILL.md
    (Codex runs e.g. `/bin/zsh -lc 'cat .agents/skills/<name>/SKILL.md'`). This is a PROXY: Codex
    has no skill tool, it reads the file with a shell command. Reading several SKILL.md files
    counts each of them; the exit status is kept in Call.status. A read of one of Codex's bundled
    skills (skills/.system/<name>/SKILL.md) is reported as skill `.system/<name>`.
  * MCP call        = an `mcp_tool_call` item (server, tool, arguments). Under approval_policy="never"
    Codex blocks calls to servers it has not been told to trust ("MCP tool call requires approval,
    but approval policy is never") after the model emitted them, so selection is still observed,
    but the agent sees that error instead of the stub result. The adapter therefore sets
    default_tools_approval_mode="approve" on each stub server. Call.status keeps the error text.
  * discovery       = Codex's MCP resource helpers (list_mcp_resources, ...)
  * built-ins       = other commands (shell), web_search, file_change, ... (web_search items carry
    a duplicate "id" key; json keeps the last one, which is the same in started and completed)
  * step            = number of tool items completed before the call started (dense-ranked)
  * termination     = turn.completed -> completed; turn.failed / error -> api_error or harness_error.
    `error` events whose message starts with "Reconnecting..." are retries, counted in
    info["reconnects"], not failures. Codex exec has no turn cap; the observation window is the timeout.
  * exposure        = not in the stream: Codex reports neither the skills it loaded nor MCP startup
    failures (a server that cannot start leaves no trace in stdout or stderr). The runner uses the
    stub servers' own tools/list log instead.
Isolation: a scratch CODEX_HOME (logged in with an API key, nothing else), --ignore-user-config,
skills.bundled.enabled=false (otherwise Codex installs 5 bundled skills such as skill-creator and
imagegen into $CODEX_HOME/skills/.system, enabled by default; with the flag, a live run asked to name
its skills listed only the installed one), -s read-only, --ephemeral; skills are in .agents/skills/
of the throwaway folder.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from typing import List, Optional, Tuple

from .base import RATE_LIMIT_RE, Adapter, Call, Trace, dense_steps, iter_events

SKILL_PATH = re.compile(r"skills/(\.system/)?([A-Za-z0-9][A-Za-z0-9._\-]*)/SKILL\.md")
DISCOVERY = {"list_mcp_resources", "list_mcp_resource_templates", "read_mcp_resource"}
TOOL_ITEMS = {"command_execution", "mcp_tool_call", "web_search", "file_change"}


def parse_jsonl(lines: List[str], index: Optional[dict] = None) -> Trace:
    tr = Trace()
    completed_tools = 0
    by_item = {}   # item id -> list of Call objects created for it
    for ln, e in iter_events(lines):
        tr.n_events += 1
        typ = e.get("type")
        it = e.get("item") or {}
        itype = it.get("type")
        iid = it.get("id")
        if typ in ("item.started", "item.completed", "item.updated") and itype in TOOL_ITEMS:
            if iid not in by_item:
                calls = []
                if itype == "command_execution":
                    cmd = it.get("command") or ""
                    names = []
                    for sysdir, n in SKILL_PATH.findall(cmd):
                        n = ".system/" + n if sysdir else n
                        if n not in names:
                            names.append(n)
                    if names:
                        calls = [Call("skill", n, completed_tools, ln, "command_execution", {"command": cmd}) for n in names]
                    else:
                        calls = [Call("builtin", "shell", completed_tools, ln, "command_execution", {"command": cmd})]
                elif itype == "mcp_tool_call":
                    server, tool = str(it.get("server") or ""), str(it.get("tool") or "")
                    args = it.get("arguments") if isinstance(it.get("arguments"), dict) else None
                    if server == "codex" or tool in DISCOVERY:
                        calls = [Call("discovery", tool, completed_tools, ln, "mcp_tool_call", args)]
                    else:
                        calls = [Call("tool", "%s.%s" % (server, tool), completed_tools, ln, "mcp_tool_call", args)]
                else:
                    calls = [Call("builtin", itype, completed_tools, ln, itype, None)]
                by_item[iid if iid is not None else ("line", ln)] = calls
                tr.calls += calls
            if typ == "item.completed":
                for c in by_item.get(iid if iid is not None else ("line", ln), []):
                    if itype == "command_execution":
                        c.status = "exit=%s" % it.get("exit_code")
                    elif it.get("status") is not None:
                        c.status = str(it.get("status"))
                        err = it.get("error")
                        msg = err.get("message") if isinstance(err, dict) else err
                        if msg:
                            c.status += ": %s" % str(msg)[:200]
                completed_tools += 1
        elif typ == "thread.started":
            tr.info["thread_id"] = e.get("thread_id")
        elif typ == "turn.completed":
            u = e.get("usage") or {}
            if tr.usage:  # several turns: sum the counters
                for k, v in u.items():
                    if isinstance(v, (int, float)):
                        tr.usage[k] = tr.usage.get(k, 0) + v
            else:
                tr.usage = dict(u)
            tr.termination = "completed"
        elif typ == "error" and str(e.get("message") or "").startswith("Reconnecting"):
            tr.info["reconnects"] = tr.info.get("reconnects", 0) + 1
        elif typ in ("turn.failed", "error"):
            msg = json.dumps(e)[:400]
            tr.termination = "api_error" if RATE_LIMIT_RE.search(msg) else "harness_error"
            tr.error = msg
    dense_steps(tr.calls)
    return tr


class CodexAdapter(Adapter):
    name = "codex"
    layout = "codex"
    paid = True

    def __init__(self, model: Optional[str] = None, effort: str = "medium", codex_home: Optional[str] = None,
                 codex_bin: Optional[str] = None, timeout: int = 300, ignore_user_config: bool = True,
                 extra_args: Optional[List[str]] = None, web_search: bool = False, bundled_skills: bool = False,
                 skill_tokens: Optional[int] = None):
        if not codex_home:
            raise ValueError("Codex needs --codex-home: a scratch CODEX_HOME logged in with an API key only, so your "
                             "own Codex settings, skills and MCP servers do not leak into the runs. "
                             "Pass --codex-home default to use ~/.codex anyway (not recommended).")
        self.model = model
        self.effort = effort
        self.codex_home = None if codex_home == "default" else os.path.abspath(os.path.expanduser(codex_home))
        self.bin = codex_bin or os.environ.get("CODEX_BIN") or shutil.which("codex") or \
            "/Applications/Codex.app/Contents/Resources/codex-cli/bin/codex"
        self.timeout = timeout
        self.ignore_user_config = ignore_user_config
        self.extra = list(extra_args or [])
        self.web_search = web_search
        self.bundled_skills = bundled_skills
        self.skill_tokens = skill_tokens

    def capture_command(self, request: str, ws: str, cfg: str, port: int):
        """The run command pointed at a local stand-in for the model API (see listing.py)."""
        cmd, env, stdin = self.command(request, ws, cfg, {}, {})
        req = cmd.pop()
        cmd += ["-c", 'model_provider="capture"', "-c", 'model_providers.capture.name="capture"',
                "-c", 'model_providers.capture.base_url="http://127.0.0.1:%d/v1"' % port,
                "-c", 'model_providers.capture.wire_api="responses"',
                "-c", "model_providers.capture.request_max_retries=0", "-c", "model_providers.capture.stream_max_retries=0", req]
        return cmd, env, stdin

    def config_id(self) -> str:
        return "codex/%s/%s" % (self.model or "default", self.effort)

    def version(self) -> Optional[str]:
        try:
            return subprocess.run([self.bin, "--version"], capture_output=True, text=True, timeout=30).stdout.strip() or None
        except Exception:
            return None

    def describe(self) -> dict:
        return {"adapter": self.name, "model_requested": self.model, "reasoning_effort": self.effort,
                "turn_cap": None, "observation_window": "one exec turn, no turn cap, timeout %ds" % self.timeout,
                "timeout_s": self.timeout, "codex_home": "scratch" if self.codex_home else "default (~/.codex)",
                "skill_layout": ".agents/skills/<name>/SKILL.md",
                "detector": "command reading skills/<name>/SKILL.md = skill selection (proxy); mcp_tool_call = MCP call",
                "bundled_skills": "left on" if self.bundled_skills else "disabled (skills.bundled.enabled=false)",
                "web_search": "on" if self.web_search else 'off (web_search="disabled")',
                "listing_budget": ("%d tokens (skills.max_context_tokens)" % self.skill_tokens) if self.skill_tokens else "harness default",
                "mcp_approval": "stub servers auto-approved (default_tools_approval_mode=approve)",
                "extra_args": self.extra}

    def command(self, request: str, ws: str, cfg: str, mcp_servers: dict, job: dict) -> Tuple[List[str], dict, Optional[str]]:
        cmd = [self.bin, "exec", "--json", "--ephemeral", "--skip-git-repo-check"]
        if self.ignore_user_config:
            cmd.append("--ignore-user-config")
        cmd += ["-s", "read-only", "-c", 'approval_policy="never"', "-c", 'model_reasoning_effort="%s"' % self.effort]
        if not self.bundled_skills:
            cmd += ["-c", "skills.bundled.enabled=false"]
        if not self.web_search:
            cmd += ["-c", 'web_search="disabled"']  # otherwise Codex answers lookups from the web and the MCP tool looks missed
        if self.skill_tokens:
            cmd += ["-c", "skills.max_context_tokens=%d" % self.skill_tokens]
        if self.model:
            cmd += ["-c", 'model="%s"' % self.model]
        for s, c in sorted(mcp_servers.items()):
            cmd += ["-c", 'mcp_servers.%s.command=%s' % (s, json.dumps(c["command"])),
                    "-c", "mcp_servers.%s.args=%s" % (s, json.dumps(c["args"])),
                    "-c", 'mcp_servers.%s.default_tools_approval_mode="approve"' % s]
        cmd += self.extra
        if request.startswith("-"):
            cmd.append("--")
        cmd.append(request)
        env = {"CODEX_HOME": self.codex_home} if self.codex_home else {}
        return cmd, env, None

    def parse(self, lines: List[str], index: dict) -> Trace:
        return parse_jsonl(lines, index)
