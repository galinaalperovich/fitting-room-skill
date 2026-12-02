"""Shared adapter pieces: the normalised trace, raw-log writing, and the adapter interface.

Every adapter runs the agent as a subprocess whose stdout (a JSON event stream) goes straight into
a raw log file. Detections are then parsed FROM THAT FILE, and each detected call keeps the line
number it came from, so every count in a report can be traced to a line in a raw log.

Raw log format (JSON lines):
  line 1         {"fittingroom_raw": 1, "cmd": [...], "cwd": "...", "env_overrides": {...}}
  lines 2..n-1   the agent's stdout, byte for byte
  last line      {"fittingroom_raw_footer": 1, "returncode": .., "timed_out": .., "duration_s": .., "stderr_tail": ".."}
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from dataclasses import asdict, dataclass, field
from typing import Iterator, List, Optional, Tuple

# termination values; the first group are routing outcomes, the second are infrastructure failures
TERMINATIONS_OK = ("completed", "turn_limit")
TERMINATIONS_INFRA = ("timeout", "api_error", "harness_error", "exposure_error", "unknown")
KINDS = ("skill", "tool", "builtin", "discovery")

SECRET_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"sk-(?:proj-|svcacct-)?[A-Za-z0-9_\-]{20,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{20,}"),
    re.compile(r"(?i)(\"?(?:api[_-]?key|authorization|x-api-key)\"?\s*[:=]\s*\"?)[A-Za-z0-9._\-]{16,}"),
]
RATE_LIMIT_RE = re.compile(r"(rate.?limit|usage limit|\b429\b|too many requests|overloaded|quota)", re.I)


@dataclass
class Call:
    kind: str                 # skill | tool | builtin | discovery
    name: str                 # skill name, 'server.tool', or the built-in tool name
    step: int                 # 0 = first batch of tool calls (before any tool result reached the model)
    line: int                 # 1-based line in the raw log where the call was observed
    raw_name: str = ""        # name as the harness emitted it (e.g. mcp__github__create_issue)
    args: Optional[dict] = None
    status: Optional[str] = None   # e.g. Codex command exit code / mcp call status
    subagent: bool = False

    @property
    def cid(self) -> Optional[str]:
        return ("%s:%s" % (self.kind, self.name)) if self.kind in ("skill", "tool") else None


@dataclass
class Trace:
    calls: List[Call] = field(default_factory=list)
    termination: str = "unknown"
    exposed: dict = field(default_factory=dict)     # what the harness says it loaded (if it says)
    usage: Optional[dict] = None
    cost_usd: Optional[float] = None
    cost_basis: str = "not reported"
    model_resolved: Optional[str] = None
    harness_version: Optional[str] = None
    info: dict = field(default_factory=dict)        # e.g. num_turns, api key source (never the key)
    error: Optional[str] = None
    n_events: int = 0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["calls"] = [asdict(c) for c in self.calls]
        return d


# --------------------------------------------------------------------------- raw logs
def redact(text: str) -> Tuple[str, int]:
    n = 0
    for rx in SECRET_PATTERNS:
        if rx.groups:
            text, k = rx.subn(lambda m: m.group(1) + "[REDACTED]", text)
        else:
            text, k = rx.subn("[REDACTED]", text)
        n += k
    return text, n


# What a harness started from a plain terminal would see. Everything else is dropped, above all the variables a
# running Claude session or the Claude desktop app puts in its child processes' environment (CLAUDE_CODE_ENTRYPOINT,
# CLAUDECODE, CLAUDE_CODE_SESSION_ID, ...). With those, a headless Claude Code run gets extra built-in skills and
# tools, including tools signed in as you, and stops being comparable with a run started by hand.
PASS_ENV = ("HOME", "PATH", "USER", "LOGNAME", "SHELL", "TERM", "LANG", "LANGUAGE", "TZ", "TMPDIR", "TEMP", "TMP",
            "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS", "REQUESTS_CA_BUNDLE",
            "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "no_proxy", "all_proxy",
            "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME",
            "SYSTEMROOT", "APPDATA", "LOCALAPPDATA", "USERPROFILE", "PATHEXT", "COMSPEC", "HOMEDRIVE", "HOMEPATH",
            "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
            "CLAUDE_CODE_USE_FOUNDRY", "CLOUD_ML_REGION", "CODEX_HOME")
PASS_ENV_PREFIXES = ("LC_", "ANTHROPIC_", "OPENAI_", "AWS_", "GOOGLE_", "VERTEX_", "AZURE_")
SESSION_MARKERS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_AGENT_SDK_VERSION")


def clean_environment(environ: Optional[dict] = None) -> dict:
    """The caller's environment reduced to what a plain terminal provides (see PASS_ENV)."""
    environ = os.environ if environ is None else environ
    return {k: v for k, v in environ.items() if k in PASS_ENV or k.startswith(PASS_ENV_PREFIXES)}


def session_markers(environ: Optional[dict] = None) -> List[str]:
    """Names of variables showing that we were started by a Claude session or the Claude desktop app."""
    environ = os.environ if environ is None else environ
    return [k for k in SESSION_MARKERS if environ.get(k)]


def run_logged(cmd: List[str], cwd: str, raw_path: str, env_overrides: Optional[dict] = None,
               stdin_text: Optional[str] = None, timeout: float = 300, header_extra: Optional[dict] = None,
               base_env: Optional[dict] = None) -> dict:
    """Run cmd with stdout streamed into raw_path (after a header line). Returns the footer dict.
    Partial output survives a timeout because it is already on disk. base_env: the environment to start
    from (default: the caller's own)."""
    os.makedirs(os.path.dirname(raw_path), exist_ok=True)
    env = dict(os.environ if base_env is None else base_env)
    env.update(env_overrides or {})
    header = {"fittingroom_raw": 1, "cmd": cmd, "cwd": cwd, "env_overrides": env_overrides or {},
              "env_base": "inherited" if base_env is None else "clean",
              "stdin_chars": len(stdin_text) if stdin_text is not None else None}
    header.update(header_extra or {})
    err_path = raw_path + ".stderr"
    t0 = time.time(); timed_out = False
    with open(raw_path, "w", encoding="utf-8") as out, open(err_path, "w", encoding="utf-8") as err:
        out.write(json.dumps(header) + "\n"); out.flush()
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=out, stderr=err,
                                stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL, text=True)
        try:
            if stdin_text is not None:
                proc.communicate(stdin_text, timeout=timeout)
            else:
                proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            proc.wait()
    stderr = open(err_path, encoding="utf-8", errors="replace").read()
    os.remove(err_path)
    footer = {"fittingroom_raw_footer": 1, "returncode": proc.returncode, "timed_out": timed_out,
              "duration_s": round(time.time() - t0, 2), "stderr_tail": stderr[-4000:]}
    with open(raw_path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        needs_nl = False
        if fh.tell() > 0:
            fh.seek(-1, os.SEEK_END)
            needs_nl = fh.read(1) != b"\n"
    with open(raw_path, "a", encoding="utf-8") as fh:
        fh.write(("\n" if needs_nl else "") + json.dumps(footer) + "\n")
    # defensive: never keep anything that looks like a credential
    text = open(raw_path, encoding="utf-8", errors="replace").read()
    clean, n = redact(text)
    if n:
        with open(raw_path, "w", encoding="utf-8") as fh:
            fh.write(clean)
        footer["redactions"] = n
    return footer


def read_raw(raw_path: str) -> List[str]:
    """Lines of a raw log; logs stored gzip-compressed (.gz, used for imported study runs) are read the same way."""
    if raw_path.endswith(".gz"):
        import gzip
        with gzip.open(raw_path, "rt", encoding="utf-8", errors="replace") as fh:
            return fh.read().splitlines()
    return open(raw_path, encoding="utf-8", errors="replace").read().splitlines()


def iter_events(lines: List[str]) -> Iterator[Tuple[int, dict]]:
    """(1-based line number, event) for every JSON object line that is not the header or footer."""
    for i, line in enumerate(lines, 1):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            e = json.loads(line)
        except Exception:
            continue
        if not isinstance(e, dict) or "fittingroom_raw" in e or "fittingroom_raw_footer" in e:
            continue
        yield i, e


def raw_header_footer(lines: List[str]) -> Tuple[dict, dict]:
    head, foot = {}, {}
    for line in lines[:1]:
        try:
            head = json.loads(line)
        except Exception:
            pass
    for line in reversed(lines[-3:]):
        try:
            d = json.loads(line)
            if "fittingroom_raw_footer" in d:
                foot = d; break
        except Exception:
            pass
    return head, foot


def dense_steps(calls: List[Call]) -> List[Call]:
    """Renumber steps 0..k in order of appearance (raw step values can have gaps)."""
    m = {s: i for i, s in enumerate(sorted({c.step for c in calls}))}
    for c in calls:
        c.step = m[c.step]
    return calls


def finalize_termination(trace: Trace, footer: dict) -> Trace:
    """Combine what the event stream said with how the process ended."""
    if footer.get("timed_out"):
        trace.termination = "timeout"
        trace.error = trace.error or "timed out after %ss" % footer.get("duration_s")
        return trace
    if footer.get("stopped_on_hit") and trace.termination not in ("completed", "turn_limit"):
        # the runner that recorded this log ended the run at the first accepted call (imported study runs)
        trace.termination = "completed"
        trace.info["stopped_on_hit"] = True
        return trace
    if trace.termination == "unknown":
        tail = footer.get("stderr_tail") or ""
        if RATE_LIMIT_RE.search(tail):
            trace.termination = "api_error"
        elif footer.get("returncode") not in (0, None) or tail.strip():
            trace.termination = "harness_error"
        trace.error = trace.error or (tail[-300:] if tail else "no terminal event in the stream")
    return trace


class Adapter:
    """Interface. Subclasses: claude_code.ClaudeCodeAdapter, codex.CodexAdapter, custom.CustomAdapter."""
    name = "base"
    layout: Optional[str] = None     # where skill stubs go: "claude", "codex" or None (passed in the job)
    paid = False                     # True: needs --allow-paid and a spend cap
    timeout = 300

    def config_id(self) -> str:
        raise NotImplementedError

    def describe(self) -> dict:
        raise NotImplementedError

    def version(self) -> Optional[str]:
        return None

    def base_env(self) -> Optional[dict]:
        """The environment a run starts from, before the command's own overrides. None: the caller's."""
        return None

    def command(self, request: str, ws: str, cfg: str, mcp_servers: dict, job: dict) -> Tuple[List[str], dict, Optional[str]]:
        raise NotImplementedError

    def parse(self, lines: List[str], index: dict) -> Trace:
        raise NotImplementedError

    def cleanup(self, trace: Trace) -> None:
        """Remove anything the harness left outside the temp folder (optional)."""
        return None
