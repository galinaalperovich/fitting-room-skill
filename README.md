<div align="center">

<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/hero-dark.png">
    <img alt="Fitting Room. Try your skills on before your agent has to. Installing more skills and MCP tools can change which one your agent picks. Fitting Room measures that on your own collection. Claude Code, Codex or your own agent; no model of its own; one dependency; every number traced to a log line." src="docs/hero-light.png">
  </picture>
</h1>

**A command-line tool for anyone who installs agent skills or MCP tools. Each one you add can change whether your agent finds the others.<br>Fitting Room runs your agent on real requests, first with only the right skill installed and then with your whole collection, and shows which skills it stops picking.**

[![CI](https://img.shields.io/github/actions/workflow/status/galinaalperovich/fitting-room-skill/test.yml?branch=main&style=flat-square&label=CI)](https://github.com/galinaalperovich/fitting-room-skill/actions/workflows/test.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-555555?style=flat-square)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776AB?style=flat-square)](pyproject.toml)
[![One dependency](https://img.shields.io/badge/dependencies-PyYAML%20only-2e9e5b?style=flat-square)](#safe-and-light)
[![No model of its own](https://img.shields.io/badge/model-none%20of%20its%20own-2e9e5b?style=flat-square)](#how-it-works)
[![Claude Code · Codex · your agent](https://img.shields.io/badge/agents-Claude%20Code%20%C2%B7%20Codex%20%C2%B7%20yours-bf8a1f?style=flat-square)](#agents)

**[Demo report](https://galinaalperovich.github.io/fitting-room-skill/demo-report/report/) · [Demo notes](demo-report/) · [Full guide](docs/guide.md)**

[Free checks](#two-free-checks) · [First real run](#your-first-real-run) · [Commands](#commands) · [How it works](#how-it-works) · [The report](#the-report) · [Agents](#agents) · [Cost](#cost) · [Safe and light](#safe-and-light) · [Limitations](#limitations)

<code>git clone https://github.com/galinaalperovich/fitting-room-skill.git</code>

<br><br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/report-dark.png">
  <img src="docs/report-light.png" alt="The top of a Fitting Room report: the share of requests where Claude Haiku picked the right skill or tool, alone and with all 60 installed, a chart for skills and MCP tools, and a forest plot of how much each skill and tool changed, biggest drop first." width="900">
</picture>

<sub>The top of the demo report: 120 requests, each run once alone and once with all 60 installed (240 runs, plus 84 extra runs as a stability check), real Claude Code with Haiku on a collection of 30 skills and 30 MCP tools. <a href="https://galinaalperovich.github.io/fitting-room-skill/demo-report/report/">Open the full report</a>, with every run and its raw log; the files are in <a href="demo-report/">demo-report/</a>.</sub>

</div>

<br>

An agent chooses a skill or an MCP tool from a list of names and short descriptions. A longer list can make an entry harder to pick, and past a certain size the harness stops showing descriptions at all. It does not hit every skill: in the demo below, skills lost ground with everything installed while MCP tools did not. You cannot see any of this from the outside: the agent just quietly does the work without your skill.

Fitting Room makes it visible. You give it your skills and MCP tools, a few requests people would really type, and the agent to test. It runs every request twice: once with only the right skill or tool installed, and once with your whole collection. Then it tells you how often the agent picked the right one, which skills lost out, what the agent did instead, and what to test next. It has no model of its own: the model is your agent's.

- **Alone, then the full closet.** The same requests in both, so the difference comes from what else is installed. Sizes in between work too.
- **See what your agent is shown.** `fittingroom listing` starts your harness against a local stand-in and reads the skill list it would send: which skills keep their description, which are cut to a name, which are dropped. Free, no model call.
- **Works with your agent.** Claude Code, Codex CLI, or any Python function. LangGraph, Anthropic and OpenAI examples are included.
- **Nothing real happens.** Skills keep their names, descriptions and invocation settings, and their instructions are swapped for a stand-in. MCP tools are answered by a stand-in server. Each run gets a fresh, empty folder.
- **A report you can check.** Whether the run is complete, the answer with its interval, each skill's change, the requests behind it, and a next test for the ones that lost out. Every number links to a raw log.
- **Safe to run.** A dry run shows the plan and the cost first, a spend budget stops new runs from starting once it is used up, and a stopped run picks up where it left off.

---

## Install

You need Python 3.9 or later.

```bash
git clone https://github.com/galinaalperovich/fitting-room-skill.git
cd fitting-room-skill
pip install .
```

This adds the `fittingroom` command. A virtual environment is a good idea (`python3 -m venv .venv`, then `source .venv/bin/activate`).

## Two free checks

Neither calls a model, so both cost nothing. Run them first.

**What is my agent shown?**

```bash
fittingroom listing --installed claude-code
```

```
claude-code listing for 220 installed skills: 235 entries (15 of the harness's own), about 28,992 characters
  described          97
  name only         123  email-security, error-debugging, expense-management, ...
```

Here 123 skills are listed by name only: the agent never sees what they are for. For Codex, use `--installed codex --adapter codex`. Add `--listing-budget 100000` to see what a raised budget would change.

**Is anything wrong with the collection itself?**

```bash
fittingroom audit --installed claude-code
```

It reports the size of the listing, look-alike skills, duplicate names, and descriptions that never say when to use them.

`--installed claude-code` collects this project's `.claude/skills`, your personal `~/.claude/skills`, and the skills of your installed plugins. `--installed codex` collects `.agents/skills`, `~/.agents/skills` and `~/.codex/skills`. To test something else, point at folders with `--skills DIR [DIR ...]`.

## Your first real run

Six steps. With Claude Code and Haiku, 10 skills with six requests each is 120 runs plus a few extra: about 10 minutes, and usually under a dollar at list price, covered by your Claude plan.

**1. Try the mechanics for free.** A small demo collection and a stand-in agent that matches words instead of calling a model:

```bash
fittingroom requests freeze examples/demo/requests.json
fittingroom run --skills examples/demo/skills --mcp-tools examples/demo/mcp_tools.json \
  --requests examples/demo/requests.frozen.json --adapter mock --out runs/demo
fittingroom report runs/demo
```

Open `runs/demo/report/index.html`. The stand-in's numbers mean nothing; they only show that everything works.

**2. Save your MCP tool definitions** (skip if you only test skills). This starts your MCP servers once to ask them for their tools:

```bash
fittingroom mcp-snapshot --config .mcp.json --out tools.json --yes-run-servers
```

**3. Write requests.** A request is what a person would type, plus the skill or tool that should handle it. Let Claude draft six per skill, then read and edit them:

```bash
fittingroom requests generate --installed claude-code --mcp-tools tools.json --method claude --out requests.json
```

See [Writing requests](#writing-requests) for what makes a good one.

**4. Freeze them,** so every result is tied to the exact requests:

```bash
fittingroom requests freeze requests.json --installed claude-code --mcp-tools tools.json
```

**5. Look at the plan, then run.** `--dry-run` prints the number of runs, the cost estimate and an example command, and runs nothing:

```bash
fittingroom run --installed claude-code --mcp-tools tools.json --requests requests.frozen.json \
  --adapter claude-code --model haiku --out runs/first --dry-run
```

Remove `--dry-run` to start. The same command resumes after a stop.

**6. Read the report.**

```bash
fittingroom report runs/first
```

It is one page, `runs/first/report/index.html`.

### It does not work

- **`fittingroom: command not found`.** pip put it somewhere that is not on your PATH. Run `python3 -m fittingroom` instead, or activate the virtual environment.
- **On a Mac, `pip install -e .` stopped working.** macOS hides some files in iCloud-synced folders (Desktop, Documents), and Python 3.13 then skips them. Keep the virtual environment outside those folders.
- **`claude: command not found`.** Install Claude Code and sign in once by running `claude`.
- **Codex refuses to start.** It needs `--allow-paid`, a spend budget and a separate Codex home folder; see [Codex CLI](#codex-cli).
- **Many runs end with an error.** Usually a rate limit. Run the same command again later: finished runs are kept and only the failed ones are retried.

## Commands

| Do this | To |
| --- | --- |
| `fittingroom listing --installed claude-code` | See what the harness shows its model for your skills. Free |
| `fittingroom audit --installed claude-code` | Check the collection itself. Free |
| `fittingroom mcp-snapshot --config .mcp.json --out tools.json --yes-run-servers` | Save your MCP servers' tool definitions. This starts the servers |
| `fittingroom requests generate ... --out requests.json` | Draft requests from your descriptions. Edit them before freezing |
| `fittingroom requests freeze requests.json` | Lock your requests with a fingerprint |
| `fittingroom run ... --dry-run` | See the plan and what it will cost. Nothing runs |
| `fittingroom run ...` | Run it. The same command resumes after a stop |
| `fittingroom status runs/first` | How far a run has got. Quick, no report |
| `fittingroom report runs/first` | Build the report in `runs/first/report/` |
| `fittingroom usage restore runs/first` | Put Claude Code's skill usage counts back to what they were before the run |
| `/fitting-room` in Claude Code or Codex | The same, guided. See [The skill](#the-skill) |

Options for `run` worth knowing:

| Option | What it does |
| --- | --- |
| `--conditions alone,20,full` | Which collection sizes to test. Default `alone,full` |
| `--listing-budget N` | Raise the skill listing budget: characters for Claude Code, tokens for Codex. Run once without and once with, and compare |
| `--confirm-flips 2` | Stability check: run a request twice more in both setups when its first result changed. Reported apart, never part of the rates. Default 2; `0` turns it off |
| `--reps 3` | Run every request more than once. These runs do count: each request's result is the mean of its runs |
| `--max-turns 8` | How many turns Claude Code gets before the run is cut off. Default 8 |
| `--max-spend-usd 5` | Spend budget: no run starts unless its estimate fits. Runs already going can end slightly above it |

### Writing requests

```json
{"requests": [
  {"target": "seo-audit", "text": "Why doesn't my landing page show up on Google?"},
  {"target": "github.create_issue", "text": "Open an issue in acme/webapp saying the login button is broken on Safari."},
  {"kind": "negative", "text": "What is 17 times 23?"}
]}
```

- `target` is a skill name, or `server.tool` for an MCP tool.
- Write requests the way people really ask, and **avoid the skill's own name**: "run an SEO audit" makes it too easy. Fitting Room flags requests that share a word with the name and reports them separately.
- **Six requests per skill** is a good number. With three, one unlucky run moves a skill by 33 points.
- Optional: `accept` lists other skills or tools that also count as right; the report marks runs that were counted right through one of them. `"kind": "negative"` marks a request nothing should answer; `"kind": "explicit"`, one that names the skill outright. Both make good checks.
- JSON, YAML and CSV all work.

### The skill

`skills/fitting-room/` is a skill that walks an agent through the same steps: it picks your harness once, runs the free checks first, always does a dry run, and asks before anything that costs money. It needs the `fittingroom` command, and offers to install it if it is missing.

**Claude Code**, as a plugin from this repository:

```
/plugin install fitting-room --marketplace galinaalperovich/fitting-room-skill
```

(On older Claude Code: `/plugin marketplace add galinaalperovich/fitting-room-skill`, then `/plugin install fitting-room@fitting-room-skill`.) Then type `/fitting-room`.

**Codex and other agents** that read Agent Skills folders: copy `skills/fitting-room/` to `~/.codex/skills/` (or your agent's skills folder) and ask for it by name.

## How it works

For every request, and for each collection size, Fitting Room:

1. Makes a temporary folder with only that set of skills and tools. Names, descriptions and invocation settings (`disable-model-invocation`, `user-invocable`, Codex `agents/openai.yaml`) are real; skill instructions are replaced by a stand-in. A skill set to run only when called by name is not tested: the report lists it apart.
2. Starts a stand-in MCP server that accepts tool calls and does nothing.
3. Starts your agent once with the request, kept apart from your own settings. For Claude Code that is `claude -p "<request>" --model haiku --max-turns 8` plus isolation flags.
4. Saves everything the agent printed, then deletes the folder.

A run counts as a pick if the agent called the right skill or tool before it stopped.

Before the first run it also captures, for free, the skill list the harness sends to the model at each collection size, so the report can tell a skill that was shown and ignored from one that was never shown.

## The report

One page that opens offline:

- **Status.** Whether every planned run was done, how many requests the comparison rests on, and whether every log was re-checked. A partial run says so before any number.
- **The answer.** How often the agent picked the right one alone and with everything installed, the change with its 95% interval, and how many requests got worse. Then the stability check: whether requests that changed on the first run changed again on extra runs.
- **One chart.** Skills and MCP tools, alone and with everything installed.
- **What the agent was shown.** How many skills kept their description in the listing, and which did not.
- **What to look at first.** The clearest drops and the skills that were weak even alone, each linked to its requests.
- **Skill by skill.** How much each skill and tool changed on its own requests, biggest drop first, with 95% intervals. With six requests a skill, a row is a lead to check, not a measurement.
- **Picked less often, and missed even alone.** The ones that lost out, and what the agent did instead.
- **The requests behind these numbers.** For each one that lost out: its description, whether it was shown, every request with a mark for alone and for everything installed, a link to the raw log, and three lines: what was seen, a possible reason, and the next test. The runs show what the agent did, not why, so the report never states a cause as fact.
- **Details, folded.** Every number with its interval, how runs ended, cost, versions and hashes, method and limits, and every run.

Next to it are `summary.json` and CSV tables of everything.

The numbers come from plain Python, with no model involved. A detector lists each skill or tool call with its line number in the raw log. Every rate uses the planned runs only, on requests that ran in every setup, with each request weighing the same; extra runs from the stability check are kept apart, because they were chosen by their result. Intervals come from resampling the requests 2,000 times with a fixed seed. Before writing, `report` re-reads every raw log and lists any run whose score no longer matches. The [guide](docs/guide.md) has every rule.

## Agents

### Claude Code

```bash
fittingroom run ... --adapter claude-code --model haiku
```

You need the `claude` command, signed in. Runs are covered by your Claude plan. Each run is `claude -p` with `--setting-sources project --strict-mcp-config --no-session-persistence`, so your own settings, memory and MCP servers stay out. A pick is a `Skill` call or an `mcp__<server>__<tool>` call.

**One thing does reach your setup: the usage record.** Claude Code keeps a count of how often you use each skill, shared by all your projects, and when the listing is too long it keeps the descriptions of the most-used skills. A pick during a test counts as a use. Two ways to deal with it:

- **Keep the test out of it.** Run `claude setup-token` once and set `CLAUDE_CODE_OAUTH_TOKEN` to the token. Fitting Room then gives every run its own copy of your record, and yours is never changed. (This path is new and has been tested with the free listing check only.)
- **Undo it afterwards.** Without a token, Fitting Room saves the counts before the run. `fittingroom usage restore runs/first` shows what changed, and `--yes` puts the old counts back (close Claude Code first; a backup of the file is kept).

### Codex CLI

```bash
fittingroom run ... --adapter codex --codex-home ~/codex-test-home --allow-paid --max-spend-usd 5
```

- **A separate Codex home.** `--codex-home` is an empty folder that you log in once with an API key: `CODEX_HOME=~/codex-test-home codex login --with-api-key`. It keeps your own Codex settings, skills and MCP servers out of the test. A ChatGPT login is not recommended here: it is rate-limited for this kind of use and behaves differently.
- **You do not move your skills.** Fitting Room copies the tested skills into `.agents/skills/` of each temporary folder.
- **A pick is a read.** Codex has no skill call to watch, so a skill counts as picked when Codex reads its `SKILL.md`.
- **It costs money.** Codex bills your OpenAI key per token, so it only runs with `--allow-paid` and a spend budget.
- **Defaults:** Codex's bundled skills and its built-in web search are off, so they cannot answer in place of your skill or tool. `--codex-web-search` turns search back on.

### Your own agent

Any Python function that takes the request and the collection:

```python
def run(request, catalog, ctx):
    tools = catalog.anthropic_tools()        # or catalog.openai_tools()
    system = catalog.skill_listing()         # the skill list, as Claude Code shows it
    # ... call your model in a loop; for every tool call it makes:
    ctx.record_call(name, args, step=step)
    result = catalog.call(name, args)        # a stand-in result
    return {"termination": "completed"}
```

```bash
fittingroom run ... --adapter custom --agent my_agent.py:run --model claude-haiku-5-5 --allow-paid --max-spend-usd 2
```

Complete examples: [LangGraph](examples/langgraph_agent.py), [Anthropic](examples/anthropic_agent.py), [OpenAI](examples/openai_agent.py).

### Other command-line agents

Cursor, Gemini CLI, OpenCode and others are not supported yet. Each needs a small adapter: how to start it on a folder, and how to read skill and tool calls from its output. `src/fittingroom/adapters/codex.py` is a short example to copy, and a pull request with an adapter is welcome.

## Cost

| Agent | Who pays | Per run (list price) |
| --- | --- | --- |
| Listing check, audit, demo stand-in | nobody | free |
| Claude Code with Haiku | your Claude plan | about $0.002 to $0.009 |
| Claude Code with Sonnet | your Claude plan | about $0.03 to $0.14 |
| Codex CLI | your OpenAI key | about $0.20 to $0.35 |
| Your own agent | your API account | what your calls cost |

The number of runs is requests × collection sizes × repetitions: 10 skills with 6 requests each, alone and full, is 120 runs, plus two more in both setups for each request whose first result changes (the stability check). The demo, 120 requests and 324 runs with Haiku (240 planned plus 84 for the stability check), came to $1.35 at list price and took about 22 minutes. The dry run prints the estimate for your plan before anything starts.

## Safe and light

- **Skills never run.** The agent sees their names and descriptions; their instructions are replaced by a stand-in.
- **MCP servers never run** during a test. A small stand-in server answers with the real tool definitions and a neutral result. (`mcp-snapshot` does start them once, and says so.)
- **Your settings, memory and servers stay out.** Each run gets a fresh, empty folder and flags that exclude them. The one exception is Claude Code's usage record, described [above](#claude-code).
- **No surprise bills.** Per-token agents need `--allow-paid` and an explicit budget. A run starts only if its estimate fits in what is left, and a run that reports no cost is charged at its estimate. A run can still cost more than estimated, so the total can end a little above the budget; for a hard limit, also set one with your provider.
- **Clean logs.** Raw logs have secrets redacted, your home folder replaced by `~`, and your own name and email replaced by `<user>`. (Claude Code tells the model your account email, and an agent drafting an issue may sign it with your name.)
- **Light.** Plain Python 3.9+, one dependency (PyYAML), no model calls of its own.

## Limitations

- It measures whether the agent picked the right skill or tool, not whether the answer was good.
- It counts only what happens within the turn limit, which is recorded with every run.
- Runs happen in an empty folder, so a request about "this file" has no file to find, and the agent may go looking for it. Compare alone with full, not either with your daily use.
- With few requests per skill, one skill's row is uncertain. The report shows the interval. More requests narrow it; `--reps` shows how much is luck on the same requests but does not add new ones.
- In Codex, a pick is inferred from reading `SKILL.md`, and that has been checked on a handful of real runs only.
- The listing check covers skills, not MCP tools.
- Results hold for the model, harness version and collection you tested.

## Background

The method comes from a study of 20 skills and 20 MCP tools hidden among up to 1,000 others: [A Closet Full of Skills and Nothing to Wear](https://galinaalperovich.github.io/closet-full-of-skills/) ([code and data](https://github.com/galinaalperovich/closet-full-of-skills)). You do not need to read it to use the tool. `--preset closet-study` runs with that study's exact settings, and `scripts/import_closet.py` turns its published skill records into a Fitting Room run folder, which the tests use to check that the same numbers come out.

## Development

Plain Python, no build step.

```
src/fittingroom/
  cli.py               the fittingroom command
  catalog.py           skills and MCP tool definitions
  audit.py             the free static check
  requests.py          load, draft, flag and freeze requests
  listing.py           what the harness shows its model (free capture)
  runner.py            collection sizes, isolation, resume, spend budget
  workspace.py         stand-in skills; stub_mcp_server.py, the stand-in MCP server
  adapters/            claude_code.py, codex.py, custom.py (and the demo stand-in)
  score.py             was the target picked, and if not, what happened
  analysis.py          rates, paired changes, intervals
  verify.py            re-reads every raw log
  report.py            the HTML page, JSON and CSV
skills/fitting-room/   the /fitting-room skill for Claude Code and Codex
.claude-plugin/        plugin and marketplace manifests
examples/              demo collection and example agents
demo-report/           the demo: inputs, raw logs and report
scripts/               build the demo, import the study
tests/                 detectors on recorded agent output, analysis on the study's data
docs/                  the full guide and the README images
```

```bash
pip install -e '.[test]'
pytest
```

The tests need no model and no network. The detectors are tested on output recorded from real Claude Code and Codex runs, and the analysis on the study's published data.

Issues and pull requests are welcome.

## License

[MIT](LICENSE). The demo collection and requests come from MIT-licensed skill repositories and from the closet-full-of-skills study (CC BY 4.0); see [demo-report/README.md](demo-report/README.md).
