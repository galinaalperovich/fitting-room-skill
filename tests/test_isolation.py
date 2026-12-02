"""What a run is allowed to inherit: the child environment, the folder it runs in, its memory folder, and what
is removed from its log."""
import json
import os

import pytest

from fittingroom.adapters import ClaudeCodeAdapter
from fittingroom.adapters.base import Trace, clean_environment, session_markers
from fittingroom.adapters.claude_code import parse_stream
from fittingroom.catalog import Skill
from fittingroom.runner import safe_tmp_root, scrub_account_data, shared_memory_path
from fittingroom.workspace import write_skills


def test_clean_environment_drops_session_variables():
    env = {"PATH": "/usr/bin", "HOME": "/home/me", "LC_ALL": "C", "ANTHROPIC_API_KEY": "k", "CLAUDE_CODE_OAUTH_TOKEN": "t",
           "CLAUDE_CODE_ENTRYPOINT": "claude-desktop", "CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "x",
           "CLAUDE_EFFORT": "high", "MCP_CONNECTION_NONBLOCKING": "true", "SOMETHING_ELSE": "1"}
    clean = clean_environment(env)
    assert set(clean) == {"PATH", "HOME", "LC_ALL", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"}
    assert session_markers(env) == ["CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID"]
    assert session_markers({"PATH": "/usr/bin"}) == []


def test_claude_adapter_uses_a_clean_environment_by_default(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "claude-desktop")
    a = ClaudeCodeAdapter(model="haiku")
    assert "CLAUDE_CODE_ENTRYPOINT" not in a.base_env() and "PATH" in a.base_env()
    assert ClaudeCodeAdapter(model="haiku", clean_env=False).base_env() is None
    cmd, env, _ = a.command("hello", "/tmp/ws", "/tmp/none", {}, {})
    assert env["DISABLE_AUTOUPDATER"] == "1" and "--effort" not in cmd
    cmd, _, _ = ClaudeCodeAdapter(model="haiku", effort="high").command("hello", "/tmp/ws", "/tmp/none", {}, {})
    assert cmd[cmd.index("--effort") + 1] == "high"
    assert ClaudeCodeAdapter(model="haiku", effort="high").config_id().endswith("/effort-high")
    assert a.describe()["environment"] == "plain-terminal variables only"


def test_safe_tmp_root_avoids_project_folders(tmp_path, monkeypatch):
    import tempfile
    repo = tmp_path / "repo"; (repo / ".git").mkdir(parents=True); inside = repo / "tmp"; inside.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(inside))
    root = safe_tmp_root()
    assert root is not None and not os.path.realpath(root).startswith(str(repo))
    plain = tmp_path / "plain"; plain.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(plain))
    assert safe_tmp_root() is None       # None means: the default temp folder is fine
    (tmp_path / "CLAUDE.md").write_text("x")
    assert safe_tmp_root() is not None   # a CLAUDE.md above the temp folder counts too


def test_shared_memory_path():
    tr = Trace(); tmp = "/var/folders/ab/T/fittingroom-x1_y2"
    assert shared_memory_path(tr, tmp) is None                                     # nothing reported: not a Claude Code run
    tr.info["memory_path"] = "~/.claude/projects/-var-folders-ab-T-fittingroom-x1-y2-ws/memory/"
    assert shared_memory_path(tr, tmp) is None                                     # its own folder
    tr.info["memory_path"] = "~/.claude/projects/-Users-me-code-myrepo/memory/"
    assert shared_memory_path(tr, tmp) == tr.info["memory_path"]                   # a repository's shared folder


def test_scrub_account_data():
    lines = [json.dumps({"fittingroom_raw": 1}),
             json.dumps({"type": "rate_limit_event", "rate_limit_info": {"utilization": 0.3}}),
             json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Artifact", "input": {"action": "list"}},
                                                                      {"type": "tool_use", "id": "t2", "name": "Read", "input": {"file_path": "a.txt"}}]}}),
             json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "My private doc https://claude.ai/artifact/abc"}]},
                         "tool_use_result": "My private doc"}),
             json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t2", "content": "file text"}]}})]
    out = scrub_account_data("\n".join(lines))
    assert "rate_limit_event" not in out and "My private doc" not in out and "file text" in out
    assert len(out.split("\n")) == len(lines) - 1
    plain = "\n".join(lines[:1] + lines[4:])
    assert scrub_account_data(plain) == plain      # nothing to remove: text returned unchanged


def test_reading_a_skill_file_is_recorded_not_counted():
    ev = [json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "a", "name": "Read", "input": {"file_path": "/x/ws/.claude/skills/pdf/SKILL.md"}}]}})]
    tr = parse_stream(ev)
    assert tr.info["skill_files_read"] == ["pdf"]
    assert [c.kind for c in tr.calls] == ["builtin"]


def test_skill_files_are_not_written_in_a_fixed_order(tmp_path):
    names = ["skill-%02d" % i for i in range(30)]
    skills = [Skill(name=n, description="d") for n in names]
    a, b = tmp_path / "a", tmp_path / "b"
    wa = write_skills(str(a), skills, "claude", "body"); wb = write_skills(str(b), list(reversed(skills)), "claude", "body")
    assert wa == wb                      # the same set gives the same order, whatever order it came in
    assert wa != names and sorted(wa) == names
