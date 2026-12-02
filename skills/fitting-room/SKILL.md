---
name: fitting-room
description: Check whether an agent still picks the right skill or MCP tool when many are installed. Use when the user asks why a skill is not triggering, whether they have too many skills or MCP tools, what their agent is shown in its skill list, or wants to test skill selection with the fittingroom command (free listing check, audit, measured runs, HTML report).
disable-model-invocation: true
argument-hint: "[listing | audit | run | report | status] [options]"
---

# fitting-room

Thin wrapper around the `fittingroom` command line tool. The user invoked `/fitting-room $ARGUMENTS`. All numbers come from the tool; never compute or estimate rates yourself.

Everything it measures is **selection within the observation window, not answer quality**. Say so whenever you report a number.

## 0. Setup, once per conversation

1. **Find the tool.** Run `fittingroom --version`, or `python3 -m fittingroom --version`. For Claude Code it must be 0.4.0 or later: you are running inside a Claude session, and earlier versions started the test agent with this session's environment (extra built-in skills and tools, some signed in as the user), which changes the result. If it is older, say so and offer to upgrade before any `listing` or `run`. If neither works, tell the user it is not installed and offer `pip install git+https://github.com/galinaalperovich/fitting-room-skill`; install only after they say yes.
2. **Pick the harness** and keep it for every later command:
   - running inside Claude Code, or the user says Claude Code: `--installed claude-code` everywhere, plus `--adapter claude-code` for `listing` and `run`.
   - running inside Codex, or the user says Codex: `--installed codex` everywhere, plus `--adapter codex --codex-home <scratch folder>` for `listing` and `run`. Never point `--codex-home` at the user's own `~/.codex` unless they insist.
   - if unclear, ask once.
   Below, `<harness flags>` means those flags. `audit`, `requests generate` and `requests freeze` take only `--installed`. Do not mix in the other harness's flags.
3. **Scope.** If the user asks about one skill ("why does X not trigger?"), test that skill's requests with the whole collection still installed: write or generate requests for X only, and keep `--installed` so the competing skills are there. Do not turn a one-skill question into a full benchmark unless they ask.

## 1. Pick the action from the arguments

- **No arguments**: the two free checks on what the user has installed, in this order. Neither calls a model.
  1. `fittingroom listing <harness flags>`. It starts the harness against a local stand-in for the model API and reads the skill list it would send. Report how many skills are **described**, **description cut**, **name only** or **not listed**, and name the ones not fully described. A skill listed by name only can only be picked for its name. Say that the stand-ins keep name, description, `when_to_use` and invocation settings, nothing else.
  2. `fittingroom audit <harness flags> --json fittingroom-audit.json`. Summarise look-alike pairs, duplicate names, skills that never say when to use them, and the size of the MCP definitions. These are heuristics about wording, not measurements.
  Then say what a measured run would add (how often the agent actually picks each skill, alone and with everything installed) and what it would cost, and ask whether to go on.
- **`listing` or `audit`**: just that check, with the user's options. `--skills DIR` tests other folders; `--listing-budget N` shows what a raised budget would change.
  If the project has an MCP config but no tool-definition file, explain that `fittingroom mcp-snapshot --yes-run-servers` would start those servers (it runs their code) and ask before doing it.
- **`run ...`**: a measurement. Follow section 2.
- **`status RUN_DIR`**: `fittingroom status RUN_DIR` and report it.
- **`report RUN_DIR`**: follow section 3.
- Anything else: pass the arguments to `fittingroom` as given and report the output.

## 2. Running a measurement

1. **Requests.** Prefer requests the user writes: a JSON, CSV or YAML file of `{target, text}`, one target per request. If another skill would also be a right answer for a request, put it in that request's `accept` list; ask the user, because what counts as right is their call. Add `"kind": "negative"` controls that nothing should serve.
   If they have none, offer drafts. `fittingroom requests generate <harness flags> --out requests.json` fills templates and calls no model. `--method claude` drafts with Claude, which is a model call: say so and ask first, and do not offer it to a Codex-only user who has no Claude Code. Show the drafts and let the user edit them, then `fittingroom requests freeze requests.json <harness flags>`.
2. **Let the tool isolate the runs. Do not help it.** It starts the agent with a plain-terminal environment, in a temporary folder outside any project, and checks that each run had a memory folder of its own. So:
   - never add `--inherit-env`, unless the user says their setup needs a variable the tool drops, and then repeat its warning to them;
   - never set `TMPDIR` to a folder inside the user's project or any git repository;
   - do not start two measurements at once, and do not compare runs made on different days or Claude Code versions as if they were one experiment: the harness version and the skill usage record both move the numbers;
   - if runs end as `exposure_error`, report the reason the tool gives (a missing stub server, or a memory folder that was not the run's own) and stop. Do not retry around it.
3. **Dry run first, always.** Add `--dry-run` to the `fittingroom run ...` command and show: runs per setup, the cost estimate, the spend budget, the stability-check note, and the example command.
4. **Ask before the real run**, quoting the run count and the cost estimate, unless the user already approved this exact run in this conversation. Defaults worth stating: setups `alone,full`, `--max-turns 8`, neutral stand-ins, budget `--max-spend-usd 10`, `--confirm-flips 2` (extra runs for requests whose first result changed; reported apart, never part of the rates).
   With Claude Code and no `CLAUDE_CODE_OAUTH_TOKEN` set, tell the user that picks during the test add to Claude Code's shared skill usage record, and that `fittingroom usage restore RUN_DIR` undoes it afterwards (it only shows the change unless `--yes` is given; never add `--yes` without their OK).
5. **Paid adapters** (`--adapter codex`, or a custom agent that calls a paid API) need `--allow-paid` and a budget. Add `--allow-paid` only after the user has approved that budget amount in this conversation. The budget stops new runs from starting; runs already in flight can end slightly above it, so for a hard limit the user should also set one with their provider.
6. **Long runs.** Start it with your host's background-job feature if it has one (it tells you when the command ends). Otherwise run it in the foreground. To check progress, run `fittingroom status RUN_DIR`, no more often than every few minutes. Re-running the same command resumes; a rate limit stops it.
7. When it finishes, follow section 3.

## 3. Reading a report

Run `fittingroom report RUN_DIR`, then summarise in this order:

1. **The status line**: complete or partial, how many requests are in the comparison, how many runs were re-checked against raw logs. If it is partial, unverified or has no comparison, say that first and do not present the rates as a result.
2. **The result**: alone vs. everything installed, the change in points with its 95% interval, how many requests got worse and better. Skills and MCP tools separately if both were tested.
3. **The stability check**, if there was one: in how many changed requests the change held.
4. **What to look at first**: the report's list. For each skill, quote what was seen (counts), the possible reason as a possibility, and the next test. Never state a cause as fact, and never recommend deleting a skill on this evidence alone.
5. **What the agent was shown**, if any skill was not fully described.
6. The path to `RUN_DIR/report/index.html`.

"No clear drop" is a valid result; do not invent a problem for every skill. A per-skill row rests on a few requests, so call it a lead to check, not a measurement.

## Rules

- Never print API keys or the contents of credential files. Raw logs are redacted, but do not paste them wholesale into the chat; quote the lines the report points to.
- Do not change the frozen request file after a run has started; freeze a new one and use a new `--out` folder. To test a change (a new description, fewer skills), rerun the same frozen requests into a new folder and compare the two reports.
- Do not describe a miss as the agent "ignoring" or "refusing" anything: the report records what was called, not why.
