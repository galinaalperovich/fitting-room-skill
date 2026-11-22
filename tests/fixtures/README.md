# Test fixtures

| File | What it is |
|---|---|
| `claude_skill_turn_limit.jsonl` | **Recorded** 2026-11-22, Claude Code 2.1.328, `--model haiku --max-turns 3`, skills `commit-writer` + `pdf-tools`, MCP stubs `weather` + `calendar`. Request: "Summarise my staged changes into a message for git." A `Skill` call (line 6), a denied `Bash` call, `Glob`, then `error_max_turns`. |
| `claude_mcp_permission_denied.jsonl` | **Recorded**, same setup, request "Will it rain in Prague tomorrow?", **before** skillcheck allowed the stub servers: `ToolSearch`, the MCP call (line 8), a `permission_denied` event, then `ToolSearch` for WebSearch and `error_max_turns`. Shows why the Claude Code adapter passes `--allowedTools mcp__<stub server>`. |
| `claude_mcp_stub_allowed.jsonl` | **Recorded**, same request with the stub servers allowed: the MCP call (line 8) reaches the stub server and gets the neutral stub result. |
| `codex_skill_read.jsonl` | **Synthetic.** Codex `exec --json` events built from the shapes the study's parsers used (`item.started`/`item.completed`, `command_execution`, `turn.completed` usage). Codex runs are billed per token, so none were recorded for v0.1. |
| `codex_multi_read_and_mcp.jsonl` | **Synthetic.** Two SKILL.md files read in one command, a failed read of a skill that is not installed, Codex's own `list_mcp_resources`, an `mcp_tool_call`, a `web_search`. |
| `codex_rate_limit.jsonl` | **Synthetic.** A run that ends in HTTP 429. |

The recorded files are skillcheck raw logs: line 1 is skillcheck's header, the last line its footer,
everything between is Claude Code's stdout. `rate_limit_event` lines (account rate-limit status) were
removed before committing; nothing else was changed. Line numbers in the tests refer to these files.
