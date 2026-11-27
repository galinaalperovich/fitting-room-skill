---
name: fitting-room
description: Check whether an agent still picks the right skill or MCP tool when many are installed. Use when the user asks why a skill is not triggering, whether they have too many skills or MCP tools, what their agent is shown in its skill list, or wants to test skill selection with the fittingroom command (free listing check, audit, measured runs, HTML report).
disable-model-invocation: true
argument-hint: "[listing | audit | run | report] [options]"
---

# fitting-room

Thin wrapper around the `fittingroom` command line tool. The user invoked `/fitting-room $ARGUMENTS`.

Everything it measures is **selection within the observation window, not answer quality**. Say so whenever you report a number.

## 0. Find the tool

Run `fittingroom --version`. If that fails, try `python3 -m fittingroom --version`. If neither works, tell the user it is not installed and how to install it (`pip install <path or git URL of the fittingroom repository>`); do not install anything without their OK.

## 1. Pick the action from the arguments

- **No arguments**: the two free checks on what the user has installed, in this order. Neither calls a model.
  1. `fittingroom listing --installed claude-code` (in Codex: `--installed codex --adapter codex --codex-home <scratch folder>`). It starts the harness against a local stand-in and reads the skill list it would send. Report how many skills are **described**, **description cut**, **name only** or **not listed**, and name the ones that are not fully described. A skill listed by name only can only be picked for its name.
  2. `fittingroom audit --installed claude-code --json fittingroom-audit.json`. Summarise look-alike pairs, duplicate names, skills that never say when to use them, and the size of the MCP definitions.
  Then say what a measured run would add (how often the agent actually picks each skill, alone and with everything installed) and what it would cost, and ask whether to go on.
- **`listing` or `audit`**: just that check, with the user's options. `--skills DIR` tests other folders; `--listing-budget N` shows what a raised budget would change.
  If the project has an MCP config but no tool-definition file, explain that `fittingroom mcp-snapshot --yes-run-servers` would start those servers (it runs their code) and ask before doing it.
- **`run ...`**: a measurement. Follow section 2.
- **`report RUN_DIR`**: `fittingroom report RUN_DIR`, then summarise the headline (target alone vs. everything installed, how many requests got worse), what the agent was shown, the skills that lost out with the report's "what to try" line for each, and give the path to `RUN_DIR/report/index.html`. Mention the audit-trail line (raw logs re-parsed / matching).
- Anything else: pass the arguments to `fittingroom` as given and report the output.

## 2. Running a measurement

1. **Requests.** Prefer requests the user writes (a JSON/CSV/YAML file of `{target, text}`; one target per request; add `"kind": "negative"` controls that nothing should serve). If they have none, offer `fittingroom requests generate --installed claude-code --method claude --out requests.json` (six per skill), show the drafts, and let the user edit them. Then `fittingroom requests freeze requests.json`.
2. **Dry run first, always.** Add `--dry-run` to the user's `fittingroom run ...` command and show: number of runs per condition, the cost estimate, the spend cap, and the example command.
3. **Ask before the real run**, quoting the run count and the cost estimate. Defaults worth stating: conditions `alone,full`, `--max-turns 8`, neutral stand-ins, cap `--max-spend-usd 10`.
   With Claude Code and no `CLAUDE_CODE_OAUTH_TOKEN` set, tell the user that picks during the test add to Claude Code's shared skill usage record, and that `fittingroom usage restore RUN_DIR` undoes it afterwards (it only shows the change unless `--yes` is given; never add `--yes` without their OK).
4. **Paid adapters** (`--adapter codex`, or a custom agent that calls a paid API) need `--allow-paid` and a cap. Add `--allow-paid` only after the user has approved that specific cap amount in this conversation. Codex also needs `--codex-home` pointing at a scratch CODEX_HOME logged in with an API key; never use their personal `~/.codex` unless they insist.
5. Run it in the background for anything longer than a couple of minutes, and do not poll. The run folder resumes if re-run with the same command; a rate limit stops it.
6. When it finishes, run `fittingroom report RUN_DIR` and summarise as in section 1.

## Rules

- Never print API keys or the contents of credential files. Raw logs are redacted, but do not paste them wholesale into the chat; quote the lines the report points to.
- Do not change the frozen request file after a run has started; freeze a new one and use a new `--out` folder.
- Do not describe a miss as the agent "ignoring" or "refusing" anything: the report records what was called, not why.
