---
name: fitting-room
description: Measure how often the agent selects the right skill or MCP tool for a request, and how that changes as more skills and tools are installed, with the fittingroom CLI (static audit, runs, HTML report).
disable-model-invocation: true
argument-hint: "[audit | run | report] [options]"
---

# fitting-room

Thin wrapper around the `fittingroom` command line tool. The user invoked `/fitting-room $ARGUMENTS`.

Everything it measures is **selection within the observation window, not answer quality**. Say so whenever you report a number.

## 0. Find the tool

Run `fittingroom --version`. If that fails, try `python3 -m fittingroom --version`. If neither works, tell the user it is not installed and how to install it (`pip install <path or git URL of the fittingroom repository>`); do not install anything without their OK.

## 1. Pick the action from the arguments

- **No arguments, or `audit`**: run the free static audit on this project:
  `fittingroom audit --json fittingroom-audit.json` (it finds `.claude/skills`, `.agents/skills` and `.mcp.json` by itself; pass `--skills DIR` / `--mcp-tools FILE` if the user names other locations). Summarise: listing size against the Claude Code and Codex budgets, how many descriptions would be dropped or shortened, skills that never say when to use them, look-alike pairs, duplicate names, MCP definition tokens. If the project has an MCP config but no tool-definition file, explain that `fittingroom mcp-snapshot --yes-run-servers` would start those servers (it runs their code) and ask before doing it.
- **`run ...`**: a measurement. Follow section 2.
- **`report RUN_DIR`**: `fittingroom report RUN_DIR`, then summarise the headline (target alone vs. full catalog, the paired change with its 95% interval, the at-risk list) and give the path to `RUN_DIR/report/index.html`. Mention the audit-trail line (raw logs re-parsed / matching).
- Anything else: pass the arguments to `fittingroom` as given and report the output.

## 2. Running a measurement

1. **Requests.** Prefer requests the user writes (a JSON/CSV/YAML file of `{target, text}`; one target per request; add `"kind": "negative"` controls that nothing should serve). If they have none, offer `fittingroom requests generate --out requests.json`, show the drafts, and let the user edit them. Then `fittingroom requests freeze requests.json`.
2. **Dry run first, always.** Add `--dry-run` to the user's `fittingroom run ...` command and show: number of runs per condition, the cost estimate, the spend cap, and the example command.
3. **Ask before the real run**, quoting the run count and the cost estimate. Defaults worth stating: conditions `alone,full`, `--max-turns 4`, neutral stubs, cap `--max-spend-usd 10`.
4. **Paid adapters** (`--adapter codex`, or a custom agent that calls a paid API) need `--allow-paid` and a cap. Add `--allow-paid` only after the user has approved that specific cap amount in this conversation. Codex also needs `--codex-home` pointing at a scratch CODEX_HOME logged in with an API key; never use their personal `~/.codex` unless they insist.
5. Run it in the background for anything longer than a couple of minutes, and do not poll. The run folder resumes if re-run with the same command; a rate limit stops it.
6. When it finishes, run `fittingroom report RUN_DIR` and summarise as in section 1.

## Rules

- Never print API keys or the contents of credential files. Raw logs are redacted, but do not paste them wholesale into the chat; quote the lines the report points to.
- Do not change the frozen request file after a run has started; freeze a new one and use a new `--out` folder.
- Do not describe a miss as the agent "ignoring" or "refusing" anything: the report records what was called, not why.
