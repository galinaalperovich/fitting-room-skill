# Fitting Room: the full guide

The [README](../README.md) is the short version. This page has every option, rule and number behind it.

**How often does your agent select the right skill or tool for a request, and how does that change as you install more of them?**

`fittingroom` runs the same frozen requests against an agent twice or more: once with only the intended skill or MCP tool installed, and once with your whole collection. Then it reports how often the agent selected the intended one, with paired differences and 95% intervals. It works with Claude Code, Codex CLI, and your own agents (LangGraph, plain function-calling loops on the Anthropic or OpenAI APIs, anything you can call from Python).

> Everything it reports is **selection within the observation window, not answer quality**. Skill bodies and tool results are stubs, so nothing is actually done; the tool measures whether the agent reached for the right component.

It grew out of the study [*A Closet Full of Skills and Nothing to Wear*](https://galinaalperovich.github.io/closet-full-of-skills/) ([code and data](https://github.com/galinaalperovich/closet-full-of-skills)): 4,674 runs in which designated-skill selection fell from 78–100% with the skill alone to 10–34% with about 1,000 skills installed. `fittingroom` packages that method so you can run it on your own collection, and fixes what the study could not check (no raw logs, stubs that ended episodes early, unrecorded observation windows).

Status: v0.4. The analysis reproduces the study's published Haiku numbers exactly (see [Reproducing the study](#reproducing-the-study)).

---

## Install

Python 3.9 or newer. The only dependency is PyYAML.

```bash
pip install .                    # from a checkout of this repository
pip install -e '.[test]'         # for development (pytest)
pip install -e '.[langgraph]'    # to try the LangGraph example
```

On macOS with Python 3.13, an editable install inside an iCloud-synced folder (Desktop, Documents) can stop working because macOS marks the `.pth` file hidden and Python 3.13 skips hidden `.pth` files. Put the virtual environment outside those folders, or run `chflags nohidden <venv>/lib/python3.13/site-packages/*.pth`.

## Quick start

```bash
# 1. Free static audit: listing size vs harness budgets, look-alike skills, missing "when to use"
fittingroom audit --skills .claude/skills --mcp-tools tools.json

# 2. Requests: write your own (preferred), or draft them from descriptions and edit
fittingroom requests generate --skills .claude/skills --out requests.json
fittingroom requests freeze requests.json            # -> requests.frozen.json + sha256

# 3. Plan and cost estimate; nothing runs
fittingroom run --skills .claude/skills --requests requests.frozen.json \
  --adapter claude-code --model haiku --conditions alone,full --out runs/first --dry-run

# 4. Run (resumable: the same command continues where it stopped)
fittingroom run --skills .claude/skills --requests requests.frozen.json \
  --adapter claude-code --model haiku --conditions alone,full --out runs/first

# 5. Report: runs/first/report/index.html plus JSON and CSV
fittingroom report runs/first
```

Try it without any model calls on the bundled demo catalog with the deterministic mock agent:

```bash
fittingroom requests freeze examples/demo/requests.json
fittingroom run --skills examples/demo/skills --mcp-tools examples/demo/mcp_tools.json \
  --requests examples/demo/requests.frozen.json --adapter mock --conditions alone,6,full --out runs/demo
fittingroom report runs/demo
```

The mock agent is word matching, not a model: its numbers mean nothing. For a report from real runs, see [`demo-report/`](../demo-report/).

From Claude Code you can also run it as **`/fitting-room`**: install the plugin (`/plugin install fitting-room --marketplace galinaalperovich/fitting-room-skill`) or copy [`skills/fitting-room/`](../skills/fitting-room/) into `~/.claude/skills/` or your project's `.claude/skills/`. It is invoked by name only (`disable-model-invocation: true`), always does a dry run first and asks before spending.

### All commands

| Command | What it does |
| --- | --- |
| `fittingroom listing --installed claude-code` | What the harness shows its model for your skills. Free |
| `fittingroom audit --installed claude-code` | Static checks on the collection. Free |
| `fittingroom mcp-snapshot --config .mcp.json --out tools.json --yes-run-servers` | Save your MCP servers' tool definitions. Starts the servers once |
| `fittingroom requests generate ... --out requests.json` | Draft requests from descriptions (`--method claude` drafts with Claude, a model call) |
| `fittingroom requests freeze requests.json` | Lock the requests with a fingerprint |
| `fittingroom run ... [--dry-run]` | The plan and cost, or the run. The same command resumes |
| `fittingroom status RUN_DIR` | How far a run has got |
| `fittingroom report RUN_DIR` | The report in `RUN_DIR/report/` |
| `fittingroom usage restore RUN_DIR [--yes]` | Put Claude Code's skill usage counts back |

`--installed claude-code` collects this project's `.claude/skills`, your `~/.claude/skills` and your plugins' skills; `--installed codex` collects `.agents/skills`, `~/.agents/skills` and `~/.codex/skills`. `--skills DIR [DIR ...]` points at any folders.

### Run options worth knowing

| Option | What it does |
| --- | --- |
| `--conditions alone,20,full` | Which collection sizes to test. Default `alone,full` |
| `--listing-budget N` | Raise the skill listing budget (Claude Code characters, Codex tokens). Run once without and once with |
| `--confirm-flips 2` | Re-run check: two more runs in both setups for a request whose first result changed. Reported apart, never in the rates. `0` turns it off |
| `--reps 3` | Run every request more than once; each request's result is the mean of its runs |
| `--max-turns 8` | Turns Claude Code gets before the run is cut off |
| `--claude-effort high` | Claude Code's `--effort`. Unset, the harness default applies (medium for current models). In the study behind the tool, high effort raised one model's rate by 7 points at 20 skills |
| `--inherit-env` | Claude Code: give runs your whole environment instead of a plain-terminal one (see [Isolation notes](#isolation-notes)). Rarely needed |
| `--max-spend-usd 5` | Spend budget: no run starts unless its estimate fits |

### Writing requests

- `target` is a skill name, or `server.tool` for an MCP tool. JSON, YAML and CSV all work.
- Write them the way people ask, and avoid the skill's own name: "run an SEO audit" makes it too easy. Requests that share a word with the name are flagged.
- Six per skill. With three, one unlucky run moves a skill by 33 points.
- `accept` lists other skills or tools that also count as right. `"kind": "negative"` is a request nothing should answer, `"kind": "explicit"` one that names the skill outright.

### If it does not work

- **`fittingroom: command not found`**: run `python3 -m fittingroom`, or activate your virtual environment.
- **`claude: command not found`**: install Claude Code and sign in once by running `claude`.
- **Codex refuses to start**: it needs `--allow-paid`, a spend budget and `--codex-home` (see [Codex CLI](#codex-cli---adapter-codex-opt-in-billed-per-token)).
- **Many runs end with an error**: usually a rate limit. Run the same command later; only failed runs are retried.

---

## What it does

### 1. Static audit (free)
`fittingroom audit` reads `SKILL.md` frontmatter and MCP tool definitions as text; it never runs anything. It reports:

- **Listing size against harness budgets.** Claude Code gives the skill listing 1% of the context window and caps each description (plus `when_to_use`) at 1,536 characters; over budget, descriptions of the least-used skills are dropped. Codex gives it 2% of the window, at most 10,000 tokens, and shortens descriptions first. The audit gives the size in characters and in tokens (characters ÷ 4), how many descriptions would be dropped (as a range, because which ones depends on usage history) or how short they would get. The budgets are parameters (`--claude-context-window`, `--codex-context-window`) because both harnesses change them between releases. Sources: the [Claude Code skills docs](https://code.claude.com/docs/en/skills.md) and [Codex skills docs](https://learn.chatgpt.com/docs/build-skills), checked 2026-11-20.
- **MCP tool-definition size** per server, in tokens (characters ÷ 4) and as a share of the context window.
- **Duplicate names**, names that clash with Claude Code's built-in skills, and MCP tool names that collide after Claude Code's normalisation.
- **Look-alikes**: pairs of skills (or a skill and an MCP tool) whose description words overlap (Jaccard ≥ 0.5, same method as the study's `weight.py`).
- **Descriptions that never say when to use the skill**, plus spec problems (missing description, over 1,024 characters, invalid name, name differs from folder, broken frontmatter).

It accepts a folder of skills plus either a tool-definition file (`{server: [{name, description, inputSchema}]}`) or a Claude-style MCP config. A config alone has no definitions; `fittingroom mcp-snapshot --config .mcp.json --out tools.json --yes-run-servers` starts each stdio server and saves its `tools/list` (this runs the servers' code, hence the flag).

### 1b. Listing check (free)

`fittingroom listing` starts the harness exactly as a run would, but pointed at a local stand-in for the model API ([`listing.py`](../src/fittingroom/listing.py)). The stand-in reads the first request, answers with a canned reply, and the run ends. No model is called, nothing leaves your machine, request headers are never stored, and the request body is only parsed for the skill list.

Each installed skill gets one status: **described**, **description cut** (less than 80% of its text shown), **name only**, or **not listed**. On Claude Code 2.1.328 the whole list is capped near 30,000 characters, and past that the least-used skills keep only their names. Codex CLI 0.160.0 first shortens every description and then lists skills alphabetically until its budget runs out.

`fittingroom run` does the same capture before the first run, once per collection size (once per target skill for `alone` and the sizes in between), and saves it as `listing.json`. The report uses it to say whether a missed skill had been shown. `--no-listing-capture` skips it. The capture covers skills, not MCP tools.

### 2. Requests, frozen before any run
User-written requests are preferred: JSON, YAML or CSV with `target` and `text`, optional `accept` (equivalent components that also count) and `kind`:

| kind | meaning | correct when |
|---|---|---|
| `skill`, `tool` | a natural request written for one target | the target (or an accepted equivalent) is selected |
| `explicit` | positive control that names the component | it is selected |
| `negative` | control no installed component should serve | no skill or MCP tool is selected |

Requests that share a word with the target's name are **flagged** (`lexical_overlap`) and reported separately, because they can be matched by wording alone. `requests generate` drafts requests from descriptions (deterministic templates, or `--method claude` for headless Claude Code calls) and **removes** drafts that share a name word. `requests freeze` writes the file with the sha256 of its content; `run` refuses an unfrozen or edited file, and every run record and report carries the hash.

### 3. Runner
- **Conditions on the same requests:** `alone` (only the target installed), `full` (the whole catalog) and optional sizes such as `20,200` (the target plus N−1 others in a fixed seeded order, so smaller sets are nested in larger ones). Negative controls skip `alone`.
- **Nothing real executes.** Each skill keeps its name, description, `when_to_use` and invocation settings (`disable-model-invocation` and `user-invocable` in the frontmatter, `policy.allow_implicit_invocation` in a Codex `agents/openai.yaml`); the body is replaced by a one-line stub, and scripts, hooks and other files are not copied. A skill set to run only when called by name is listed in the report as not tested and left out of every rate. MCP tools are served by [`stub_mcp_server.py`](../src/fittingroom/stub_mcp_server.py) with their real definitions and a stub result. The default stubs are **neutral**: they do not tell the agent to stop (the study's "Reply with one short sentence" ended multi-step tasks after the first call). `--stub-style terminal` reproduces the study's first text, and `--preset closet-study` its final settings (its skill text, "Done." for tools, 3 turns for skill requests and 8 for tool requests, Codex's bundled skills left on).
- **Fresh throwaway folder per run**, deleted afterwards (`--keep-workspaces` to inspect).
- **Raw logs.** The agent's stdout goes straight to `raw/<attempt>.jsonl`; detections are parsed from that file.
- **Resume and retry rule.** Re-running the same command skips finished jobs and retries only infrastructure failures (timeouts, rate limits, harness errors). A job's result is its first attempt without an infrastructure failure, never chosen by outcome. If the requests, catalog, conditions, seed, stubs or configurations change, the runner refuses the folder.
- **Spend budget, not a hard limit.** Before each run the runner reserves the run's estimated cost and starts it only if charged + reserved + that estimate fit under `--max-spend-usd` (default $10). The estimate comes from the study's measurements until three runs of that configuration and condition exist, then 1.25 × the largest observed. That is an estimate, not an upper bound: a run can cost more, so the total can end above the budget by what the runs in flight (at most `--parallel`) cost beyond their estimates. A run that reports no cost is charged at its estimate. Every run's cost, charge and estimate go to `ledger.jsonl`. For a hard limit, set one with your provider as well.
- **Execution order is shuffled** with the seed, so conditions are interleaved in time.
- **Stability check (`--confirm-flips N`, default 2).** After the planned runs, a request whose first result differs between `alone` and a larger set runs N more times in both. These runs are chosen by their outcome, so they never enter a rate: mixing them in would pull the result toward no change (with 80% alone and 40% full, the reported change would be about −28 points instead of −40). The report shows them apart: in how many changed requests the change held, reversed or did not show again.
- `fittingroom status RUN_DIR` prints how far a run folder has got without building the report.
- `--dry-run` prints runs per condition, the cost estimate and an example command, and writes nothing.

### 4. Analysis
- **Which runs count, everywhere:** the planned runs (`--reps`, default 1) only, on the **paired cohort** (requests with a kept run in every tested setup). Each request weighs the same: its result is the mean of its planned runs. The headline, the chart, the per-skill rows, the lists and the exports all use this one rule, so the two rates next to a change always subtract to it.
- Per configuration × condition: selection rate with a **95% request-cluster bootstrap interval** (2,000 resamples, seed 20261120), or, when every run agrees, a **Wilson score interval on the number of requests** (repeating a request adds runs, not requests).
- **Paired difference** alone → each condition (and between adjacent sizes) on the same requests, with requests worse / better / unchanged. When every request changed by the same amount, the bootstrap has nothing to resample and the report says the interval is not estimable instead of showing a zero-width one.
- **Status**: planned runs done, missing runs by setup, jobs that failed every attempt, requests in the comparison. A run is *complete*, *partial* (rates use only the requests that ran in every setup) or *no comparison* (no request ran in every setup; the report then shows each setup's observations and no comparison).
- **Accepted alternatives**: a run counts as picked when any component in the request's `accept` list was called; the report counts and marks runs where that was not the named target.
- **First batch = target**: whether the first skill/tool calls the model made, before any stub content reached it, included the target (initial routing).
- **Miss breakdown**, one class per run: another skill, another MCP tool, turn limit with no skill/tool, built-in tools only, no tool call.
- **At-risk list**: targets under 50% at the largest condition or losing 30 points or more, with what was picked instead, look-alikes and audit issues.
- **Next steps** in the report are written as what was seen (counts), a possible reason, and the next test. The runs record what the agent called, not why, so no reason is stated as fact, and a single look-alike pick never leads to a suggestion to remove a skill.
- Controls, the lexical-overlap split, termination and observation windows, cost.

### 5. Report
`fittingroom report RUN_DIR` writes `RUN_DIR/report/index.html` (one self-contained page, no external resources) and `summary.json` plus CSVs (`rates`, `paired`, `misses`, `per_target`, `at_risk`, `controls`, `termination`, `cost`, `runs`). The page records harness versions, model ids (requested and as reported by the harness), observation windows, seeds, the request-file hash, the catalog manifest hash and the stub texts' hashes. Example: [`demo-report/`](../demo-report/): 120 requests, 240 planned runs and 84 stability-check runs with real Claude Code.

The page starts with the run's status, then the answer, then **What to look at first** (the clearest drops and the skills weak even alone, linked to their request cards). Tooltips on the charts also open with the keyboard (Tab) and by touch.

### Testing a change

To see whether a change helps (a new description, a raised listing budget, fewer skills installed): change one thing, rerun the **same frozen requests** into a **new** `--out` folder, and compare the two reports' per-skill rows. If you rewrote a description using the requests in the report, also write a few new requests for that skill and freeze them separately, so the improvement is not just fitted to the examples you read.

---

## Auditability: from a number back to a log line

1. Every run's stdout is saved as a raw log. Line 1 is fittingroom's header (the exact command, working folder, environment overrides; your home folder is replaced by `~`), the last line is the footer (exit code, timeout, duration, stderr tail). Anything that looks like an API key is replaced by `[REDACTED]`; nothing else is changed.
2. Each detected call keeps the **line number** it came from. `runs.jsonl` stores the calls, the score and `evidence_lines`; the report's run table links each run to its raw log and those lines.
3. `fittingroom report` **re-parses every raw log** with the current detectors, recomputes which components were installed in that condition, re-scores, checks the raw log's sha256, and prints how many runs match the recorded result. Any mismatch is listed in the report.
4. The run folder keeps `plan.json` (settings, versions, seed), `requests.frozen.json`, `catalog.json` (exactly the metadata agents were shown), `catalog_manifest.json` (names and hashes) and `ledger.jsonl`.
5. All logic is plain Python with no model calls: [`score.py`](../src/fittingroom/score.py) (about 70 lines) decides selection and miss class, [`analysis.py`](../src/fittingroom/analysis.py) the statistics.

---

## Adapters

### Claude Code (`--adapter claude-code`)
Each run: `claude -p "<request>" --output-format stream-json --verbose --setting-sources project --strict-mcp-config --no-session-persistence --max-turns N [--model M] [--mcp-config cfg/mcp.json --allowedTools mcp__<stub servers>] --disallowedTools Bash`, in a temp folder holding only `.claude/skills/`.

- **Skill selection** = a `Skill` tool call (an invocation attempt; loading is not checked). **MCP call** = a `mcp__<server>__<tool>` call. `ToolSearch` is recorded as discovery; other tools are built-ins.
- `system/init` gives the loaded skills, tools, MCP server status, model id and Claude Code version; the runner checks that every installed skill was listed and that every stub server connected (a failed server is an infrastructure failure). `result` gives the termination (`error_max_turns` → turn limit) and `total_cost_usd` (a list-price estimate; on a Claude plan nothing is billed per token). `apiKeySource` is recorded, so you can see whether runs used an API key.
- **Observation window**: `--max-turns` (default 8), recorded with every run.
- **Environment**: runs start with a plain-terminal environment, not yours (see [Isolation notes](#isolation-notes)). `DISABLE_AUTOUPDATER=1` is set, so Claude Code does not update itself in the middle of a run set; the version is recorded with every run.
- **Reading a skill's file is not selecting it.** An agent that finds `.claude/skills/<name>/SKILL.md` on disk and opens it with `Read` has not called `Skill`. The run records it (`skill_files_read` in the run's trace info) and it does not count as a selection.
- **Listing budget**: `--listing-budget N` sets `SLASH_COMMAND_TOOL_CHAR_BUDGET` (characters). Your own `skillListingBudgetFraction` setting is not read, because user settings are kept out.
- **Usage record**: Claude Code's `skillUsage` (in `~/.claude.json`) decides which descriptions survive a capped listing, and every `Skill` call adds to it. With `CLAUDE_CODE_OAUTH_TOKEN` set, each run gets its own config folder holding a copy of your record. Without it, runs share your real record; the counts for the tested skills are saved to `usage_before.json` first, and `fittingroom usage restore RUN_DIR --yes` puts them back.
- Detector tests use streams recorded with Claude Code 2.1.328 (the event format is unchanged in 2.1.332) ([`tests/fixtures/`](../tests/fixtures/)).

### Codex CLI (`--adapter codex`, opt-in, billed per token)
Each run: `codex exec --json --ephemeral --skip-git-repo-check --ignore-user-config -s read-only -c approval_policy="never" -c model_reasoning_effort=... -c skills.bundled.enabled=false [-c model=...] [-c mcp_servers.<s>.command=... -c mcp_servers.<s>.args=... -c mcp_servers.<s>.default_tools_approval_mode="approve"] "<request>"` with skills in `.agents/skills/`.

- Requires `--allow-paid` **and** a spend budget, and `--codex-home` pointing at a scratch `CODEX_HOME` that holds only an API-key login (so your own Codex settings, skills and MCP servers stay out). Create one with `printenv OPENAI_API_KEY | CODEX_HOME=/path/to/empty-folder codex login --with-api-key` (or `< keyfile`; see `codex login --help`).
- **Skill selection is a proxy**: a `command_execution` whose command reads `skills/<name>/SKILL.md` (Codex runs `cat .agents/skills/<name>/SKILL.md`). Reading several files counts each; the exit status is kept. A read of one of Codex's bundled skills (`skills/.system/<name>/SKILL.md`) counts as skill `.system/<name>`, which is never an installed one. **MCP calls** are `mcp_tool_call` items; Codex's own `list_mcp_resources` & co. are discovery.
- **MCP calls need the approval mode.** Under `approval_policy="never"` Codex blocks every MCP call after the model emits it ("MCP tool call requires approval, but approval policy is never"), so the agent sees that error instead of the stub result. Selection is still observed, but post-call behaviour is not the stub's. The adapter sets `default_tools_approval_mode="approve"` on each stub server; with it, the stub servers' call log shows each call arriving (both recorded in [`tests/fixtures/`](../tests/fixtures/)).
- **Exposure is checked through the stub servers.** Codex's stream lists neither the loaded skills nor MCP startup failures (a server that cannot start leaves nothing in stdout or stderr). Codex calls `tools/list` on every MCP server at startup, before the first model request, and each stub server logs that call. A stub server with no such log line and no call is an infrastructure failure (`exposure_error`), not a routing miss.
- Cost is computed from `turn.completed` usage × the price table (`--prices` to add models). No turn cap: the observation window is the timeout.
- Detector tests use streams recorded on 2026-11-23 with Codex 0.160.0 and `gpt-6-astra` (one skill or one MCP tool installed), plus synthetic streams for cases not yet recorded (several SKILL.md files in one command, discovery, a 429).
- **Web search is off** (`web_search="disabled"`), because Codex otherwise answers lookups from the web and the MCP tool looks missed; `--codex-web-search` leaves it on. `--listing-budget N` sets `skills.max_context_tokens` (at most 10,000).

### Custom agents (`--adapter custom --agent file.py:function`)
Your function gets the request, the catalog for this run, and a context:

```python
def run(request, catalog, ctx):
    tools = catalog.anthropic_tools()        # or catalog.openai_tools(); load_skill + one tool per MCP tool
    system = catalog.skill_listing()         # "- name: description" lines, like Claude Code
    ...                                      # your loop / graph / SDK
    ctx.record_call(name, args, step)        # every tool call, as it happens (step = model turn, 0-based)
    result = catalog.call(name, args)        # stub result to hand back to the model; nothing real runs
    return {"termination": "completed"}      # or "turn_limit"; optional usage / model / cost_usd
```

Returning the ordered list of calls (`[{"name": ..., "args": ..., "step": ...}]`) also works. It runs in a subprocess (`--agent-python` chooses the interpreter, which only needs this package's `agent_api.py`), so timeouts, raw logs and re-parsing work as for the CLIs. Names resolve as: `load_skill(name=X)` → skill X; `<server>__<tool>` → MCP tool; anything else → a built-in of your agent. `ctx.max_steps` is the turn cap (`--max-turns`), `ctx.model` the `--model`, `ctx.options` the `--agent-option KEY=VALUE` pairs.

Examples, each tested with a scripted fake model (no network):

- [`examples/langgraph_agent.py`](../examples/langgraph_agent.py): a LangGraph agent; tool calls captured from `graph.stream(stream_mode="updates")`, the recursion limit reported as turn limit.
- [`examples/anthropic_agent.py`](../examples/anthropic_agent.py): a manual tool-use loop on the Claude Messages API.
- [`examples/openai_agent.py`](../examples/openai_agent.py): a function-calling loop on OpenAI Chat Completions.

Custom agents that call a paid API need `--allow-paid`, a spend budget, and `--est-cost-per-run LOW,HIGH` until they report usage; usage is priced from the table when the model is in it.

---

## Isolation notes

- **Your identity is scrubbed from raw logs.** Claude Code passes the signed-in account's email to the model, and an agent may repeat it (one demo run signed a drafted GitHub issue with it). Before a raw log is hashed and parsed, Fitting Room replaces the Claude account email and display name (from `~/.claude.json`), git's global `user.email` and `user.name`, the part of each email before the @, and anything listed in `FITTINGROOM_SCRUB` (comma-separated) with `<user>`. Strings shorter than 5 characters are left alone.

- **A plain-terminal environment.** Claude Code is started with only the variables a terminal provides (`HOME`, `PATH`, locale, proxy and certificate settings, and credentials such as `ANTHROPIC_*`, `AWS_*`, `GOOGLE_*`, `CLAUDE_CODE_OAUTH_TOKEN`). Everything else is dropped. This matters most when Fitting Room is started by its own skill, from inside a Claude Code session or the Claude desktop app: that session's environment makes a child `claude -p` load extra built-in skills and tools, including ones signed in as you. In the study behind the tool, runs started that way picked the tested skill 5 to 12 points less often at 20 skills, and one agent listed the author's private documents into a raw log. `--inherit-env` turns this off; the raw log's header says which was used (`env_base`).
- **A folder outside any project.** Run folders are made in the system temp folder. If that folder is inside a git repository, or below a `CLAUDE.md` or `AGENTS.md`, another temp folder is used, or the run stops and tells you to set `TMPDIR`. Inside a repository Claude Code shares its memory notes across the whole repository, loads that `CLAUDE.md`, and tells the model the branch, the modified files and the recent commits.
- **A memory folder of its own.** Claude Code reports the memory folder each run used. If it is not that run's own, the run is recorded as an infrastructure failure (`exposure_error`), not as a result.
- **Account data is removed from raw logs**: Claude Code's `rate_limit_event` lines (they carry your plan's usage figures) and the result of any call that lists or reads your artifacts.
- **Skill files are written in a shuffled order**, the same for the same set of names. Claude Code's file search lists files by modification time, so a fixed order would show some skills first to an agent that looks around the folder.
- **Claude Code** runs use `--setting-sources project`, so settings, skills and plugins from your home folder are not loaded (the `init` event lists exactly the installed skills plus Claude Code's built-ins). Whether a user-level `CLAUDE.md` is read cannot be seen in the event stream.
- Headless Claude Code **denies MCP calls that are not allowed**, and the agent then sees a permission denial instead of the stub (recorded in [`tests/fixtures/claude_mcp_permission_denied.jsonl`](../tests/fixtures/claude_mcp_permission_denied.jsonl)). The adapter therefore allows the stub servers (`--allowedTools mcp__<server>`); the stub servers' own call log confirms the call arrived. Selection detection is unaffected either way: the call is in the stream before the denial.
- Claude Code creates `~/.claude/projects/<folder>/memory` for every new working folder. The adapter deletes it after the run if it holds nothing but empty folders.
- **Built-in web tools are not disabled** by default (as in the study), so a run can fetch public pages. Use `--disallowed-tools Bash,WebSearch,WebFetch` to block them; that changes the configuration you are measuring.
- **Codex** needs a scratch `CODEX_HOME`; runs use `--ignore-user-config` and the read-only sandbox. On first start Codex installs 5 bundled skills (`imagegen`, `openai-docs`, `review-agent`, `skill-creator`, `skill-installer`) into `$CODEX_HOME/skills/.system`, enabled by default, so the adapter passes `skills.bundled.enabled=false`. In a check run with that flag, the agent asked to name its skills listed only the installed one. Codex also caches a plugin marketplace in `$CODEX_HOME/.tmp/plugins`; nothing from it is installed.
- Raw logs and plans replace your home folder with `~` and redact anything that looks like an API key.

## What it costs

Per-run cost measured in the study (list prices; Claude Code 2.1.332, Codex 0.160.0, up to ~1,000 skills or 791 tools):

| Configuration | Per run | Billing |
|---|---|---|
| Claude Code + Haiku | $0.002–0.008 | Claude plan: not billed per token; with an API key, billed |
| Claude Code + Sonnet | $0.03–0.14 | same |
| Claude Code + Opus 5.5 | $0.07–0.28 | same |
| Claude Code + Fable 5.2 | $0.15–0.43 | same |
| Codex + `gpt-6-astra`, skills | $0.19–0.31 | billed per token on the API key, mostly cache writes |
| Codex + `gpt-6-sol`, skills / MCP tools | $0.05–0.08 / $0.05–0.10 | billed |
| Codex + `gpt-6-astra`, one skill or one MCP tool (fittingroom check runs, 2026-11-23) | $0.20–0.30 (8 runs) | billed |

So 20 skills × 6 requests × 2 conditions = 240 runs is about $0.50–2 on Claude Code with Haiku, and on Codex about $45–75 with `gpt-6-astra` or $12–24 with `gpt-6-sol`. The dry run prints the estimate for your plan; the budget stops new runs from starting once it is used up. Each Claude Code run takes roughly 7–15 seconds; `--parallel` (default 4) runs several at once.

## Limitations

- **Selection, not quality.** A run without the target can still give a fine answer; one with the target can still fail.
- **Minimal context.** A folder that holds only the stand-in skills, stub bodies and results; requests that mention files refer to files that do not exist. An agent that searches the folder can come across a skill's file.
- **Results move with the harness version, the environment and your usage record.** Compare only runs made on the same day, version and setup.
- **Detection rules differ by harness**: a tool call in Claude Code and custom agents, a file-read proxy in Codex. Differences between configurations are not attributable to the model alone.
- **Observation windows differ** (turn cap vs timeout) and are recorded per run; turn-limited runs stay in the denominators as "not observed within the window".
- **Intervals cover these requests only**, not other requests, catalogs or filler samples. A skill's own row rests on a few requests: read it as a lead to check, not a measurement. One filler order per seed; rerun with other `--seed` values to see how much the sample matters.
- **Generated requests are weaker** than requests written by people who know the skills; they are labelled as such.
- **The Codex detector has been checked on 8 recorded runs only**: one model (`gpt-6-astra`), Codex 0.160.0, one skill or one MCP tool installed. Large catalogs and other Codex versions are untested. Codex does not list the skills it loaded, so skill exposure cannot be checked per run.
- Token figures in the audit are characters ÷ 4, not a tokenizer.

## Reproducing the study

[`scripts/import_closet.py`](../scripts/import_closet.py) converts the study's Experiment 1 records into a run folder (no raw logs; two fields approximated and flagged). [`tests/test_analysis.py`](../tests/test_analysis.py) checks that fittingroom reproduces the published Haiku numbers exactly: 81.7% (74.2–88.3) alone → 41.7% → 21.7% → 10.8% (5.8–16.7) with 1,020 skills, paired change −70.8 pp (−79.2 to −63.3), 85 requests worse and none better.

```bash
python3 scripts/import_closet.py ../closet-full-of-skills haiku runs/closet-haiku
fittingroom report runs/closet-haiku
```

[`scripts/import_closet_mcp.py`](../scripts/import_closet_mcp.py) does the same for the study's published MCP-tool runs, which come with raw logs: it rewrites each of the 480 Haiku runs into Fitting Room's raw format and re-scores it with Fitting Room's own Claude Code parser. All 480 agree with the study's strict hits (82.5% alone, 75.0% with 20 tools, 80.8% with ~220, 80.0% with 791). The study's runner ended each run at the first accepted call; the imported logs say so in their footer, and those runs count as completed.

```bash
python3 scripts/import_closet_mcp.py ../closet-full-of-skills haiku runs/closet-mcp-haiku
fittingroom report runs/closet-mcp-haiku
```

## Development

```bash
pip install -e '.[test,langgraph]'
pytest            # detectors on recorded and synthetic streams, analysis on the study fixture
```

| Path | What |
|---|---|
| `src/fittingroom/catalog.py` | Load skills and MCP definitions; component ids; manifest |
| `src/fittingroom/audit.py` | Static audit |
| `src/fittingroom/requests.py` | Load, generate, filter and freeze requests |
| `src/fittingroom/workspace.py`, `stub_mcp_server.py` | Stub skills and the stub MCP server |
| `src/fittingroom/adapters/` | `claude_code.py`, `codex.py`, `custom.py` (+ mock), raw-log handling in `base.py` |
| `src/fittingroom/agent_api.py`, `worker.py` | What a custom agent receives; the subprocess that runs it |
| `src/fittingroom/runner.py` | Conditions, resume, ledger and spend budget, stability-check runs, run records |
| `src/fittingroom/score.py`, `analysis.py`, `verify.py`, `report.py` | Scoring, statistics, raw-log re-check, HTML/JSON/CSV |
| `skills/fitting-room/SKILL.md` | The `/fitting-room` wrapper for Claude Code and Codex |
| `.claude-plugin/` | Plugin and marketplace manifests, icon |
| `scripts/render_images.py`, `scripts/demo_readme.py` | Re-render the README images; regenerate the demo notes from the report |
| `examples/` | A small demo catalog for the mock agent, and example agents (LangGraph, Anthropic, OpenAI) |
| `demo-report/` | Inputs, raw logs and report of the demo (120 requests, 356 runs); inputs built by `scripts/build_demo.py`, notes by `scripts/demo_readme.py` |
| `tests/fixtures/` | Recorded Claude Code and Codex streams, synthetic Codex streams for unrecorded cases, the imported study data |

## License

MIT for the code. The imported study records in `tests/fixtures/closet_haiku_e1/` come from [closet-full-of-skills](https://github.com/galinaalperovich/closet-full-of-skills) (CC BY 4.0).
