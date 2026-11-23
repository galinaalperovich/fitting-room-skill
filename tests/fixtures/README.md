# Test fixtures

| File | What it is |
|---|---|
| `claude_skill_turn_limit.jsonl` | **Recorded** 2026-11-22, Claude Code 2.1.328, `--model haiku --max-turns 3`, skills `commit-writer` + `pdf-tools`, MCP stubs `weather` + `calendar`. Request: "Summarise my staged changes into a message for git." A `Skill` call (line 6), a denied `Bash` call, `Glob`, then `error_max_turns`. |
| `claude_mcp_permission_denied.jsonl` | **Recorded**, same setup, request "Will it rain in Prague tomorrow?", **before** fittingroom allowed the stub servers: `ToolSearch`, the MCP call (line 8), a `permission_denied` event, then `ToolSearch` for WebSearch and `error_max_turns`. Shows why the Claude Code adapter passes `--allowedTools mcp__<stub server>`. |
| `claude_mcp_stub_allowed.jsonl` | **Recorded**, same request with the stub servers allowed: the MCP call (line 8) reaches the stub server and gets the neutral stub result. |
| `codex_recorded_skill_read.jsonl` | **Recorded** 2026-11-23, Codex 0.160.0, `gpt-6-astra`, effort medium, skill `regex-helper` alone. Request: "Give me a pattern that matches UK postcodes, with a few test strings." The skill read `cat .agents/skills/regex-helper/SKILL.md` (line 5), a `web_search` (line 7; its items carry a duplicate `"id"` key), a `python3` check (line 9), then `turn.completed` with `cache_write_input_tokens` and `reasoning_output_tokens`. Cost $0.303 at list price. |
| `codex_recorded_mcp_approval_blocked.jsonl` | **Recorded**, same setup, MCP stub `calendar` alone, request "What meetings do I have next week?", **before** the adapter set an approval mode: the `mcp_tool_call` (line 5) fails with "MCP tool call requires approval, but approval policy is never", and the stub server received nothing. |
| `codex_recorded_mcp_stub_approved.jsonl` | **Recorded**, same request with `mcp_servers.calendar.default_tools_approval_mode="approve"` and `skills.bundled.enabled=false`: the call (line 5) completes with the stub result, and the stub server's own log recorded it. |
| `codex_skill_read.jsonl` | **Synthetic.** Built before any Codex run was recorded, from the event shapes the study's parsers used. Kept because it covers `ls .agents/skills` before the read. |
| `codex_multi_read_and_mcp.jsonl` | **Synthetic.** Two SKILL.md files read in one command, a failed read of a skill that is not installed, Codex's own `list_mcp_resources`, an `mcp_tool_call`, a `web_search`. |
| `codex_rate_limit.jsonl` | **Synthetic.** A run that ends in HTTP 429. |

The recorded files are fittingroom raw logs: line 1 is fittingroom's header, the last line its footer,
everything between is the agent's stdout. Line numbers in the tests refer to these files.

- Claude Code: `rate_limit_event` lines (account rate-limit status) were removed before committing;
  nothing else was changed.
- Codex: no lines were removed. Values tied to this machine or account were replaced: the scratch
  `CODEX_HOME` path with `<scratch CODEX_HOME>`, the run's temp folder with `<tmp>`, the path of
  fittingroom's stub server with `<fittingroom>/`, the Python interpreter path with `python3`, and the
  `thread_id` with `<thread id>`. The stderr line "Reading additional input from stdin..." is Codex's own
  (its stdin is /dev/null).
