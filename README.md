<div align="center">

<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/hero-dark.png">
    <img alt="Fitting Room. Try your skills on before your agent has to. The more skills and MCP tools you install, the less often your agent picks the right one. Fitting Room measures that on your own collection. Claude Code, Codex or your own agent; no model of its own; one dependency; every number traced to a log line." src="docs/hero-light.png">
  </picture>
</h1>

**A command-line tool for anyone who installs agent skills or MCP tools. Every one you add makes the others a little harder to find.<br>Fitting Room runs your agent on real requests, first with only the right skill installed and then with your whole collection, and shows which skills it stops picking.**

[![CI](https://img.shields.io/github/actions/workflow/status/galinaalperovich/fitting-room/test.yml?branch=main&style=flat-square&label=CI)](https://github.com/galinaalperovich/fitting-room/actions/workflows/test.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-555555?style=flat-square)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776AB?style=flat-square)](pyproject.toml)
[![One dependency](https://img.shields.io/badge/dependencies-PyYAML%20only-2e9e5b?style=flat-square)](#safe-and-light)
[![No model of its own](https://img.shields.io/badge/model-none%20of%20its%20own-2e9e5b?style=flat-square)](#how-it-works)
[![Claude Code · Codex · your agent](https://img.shields.io/badge/agents-Claude%20Code%20%C2%B7%20Codex%20%C2%B7%20yours-bf8a1f?style=flat-square)](#agents)

**[Demo report](demo-report/) · [Full guide](docs/guide.md) · [The study behind it](https://galinaalperovich.github.io/closet-full-of-skills/)**

[Install](#install) · [Use](#use) · [How it works](#how-it-works) · [The report](#the-report) · [Agents](#agents) · [Cost](#cost) · [Safe and light](#safe-and-light) · [Limitations](#limitations) · [Development](#development)

<code>git clone https://github.com/galinaalperovich/fitting-room.git</code>

<br><br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/report-dark.png">
  <img src="docs/report-light.png" alt="The top of a Fitting Room report: the share of requests where Claude Haiku picked the right skill or tool, alone and with all 60 installed, a chart for skills and MCP tools, and a forest plot of how much each skill and tool changed, biggest drop first." width="900">
</picture>

<sub>The top of the demo report: 120 real Claude Code runs with Haiku on a collection of 30 skills and 30 MCP tools. The full report, with every run and its raw log, is in <a href="demo-report/">demo-report/</a>.</sub>

</div>

<br>

Fitting Room is a test bench. You give it your skills and MCP tools, a few requests people would really type, and the agent to test. It runs every request twice: once with only the right skill or tool installed, and once with your whole collection. Then it tells you how often the agent picked the right one, which skills lost out, and what the agent did instead. It has no model of its own: the model is your agent's.

- **Alone, then the full closet.** The same requests, so the difference is caused by what else is installed. Sizes in between work too.
- **Works with your agent.** Claude Code, Codex CLI, or any Python function. LangGraph, Anthropic and OpenAI examples are included.
- **A free check first.** `fittingroom audit` reads your descriptions and tool definitions without running anything: skill lists over the harness's budget, look-alike skills, descriptions that never say when to use them.
- **Nothing real happens.** Skills keep their names and descriptions, and their instructions are swapped for a stand-in. MCP tools are answered by a stand-in server. Each run gets a fresh, empty folder.
- **A report you can read in a minute.** The answer, one chart and the skills that lost out on top; every number and every run below, folded away.
- **Every number is traceable.** Each run keeps the agent's raw output, and each pick points to its line in that log. The report re-reads all logs before it is written.
- **Safe to run.** A dry run shows the plan and the cost first, a hard spend cap stops the run before it can pass, and a stopped run picks up where it left off.

---

## Install

You need Python 3.9 or later.

**1. Get the code.**

```bash
git clone https://github.com/galinaalperovich/fitting-room.git
cd fitting-room
```

**2. Install it.**

```bash
pip install .
```

This adds the `fittingroom` command. A virtual environment is a good idea (`python3 -m venv .venv`, then `source .venv/bin/activate`).

**3. Try it for free.** The repository has a small demo collection and a stand-in agent that matches words instead of calling a model:

```bash
fittingroom requests freeze examples/demo/requests.json
fittingroom run --skills examples/demo/skills --mcp-tools examples/demo/mcp_tools.json \
  --requests examples/demo/requests.frozen.json --adapter mock --conditions alone,full --out runs/demo
fittingroom report runs/demo
```

Open `runs/demo/report/index.html` in your browser. The stand-in's numbers mean nothing; they only show that everything works.

**4. Test your real agent.** See [Use](#use). For Claude Code you need the `claude` command, signed in. For Codex, the `codex` command and an OpenAI API key.

### It does not work

- **`fittingroom: command not found`.** pip put it somewhere that is not on your PATH. Run `python3 -m fittingroom` instead, or activate the virtual environment.
- **On a Mac, `pip install -e .` stopped working.** macOS hides some files in iCloud-synced folders (Desktop, Documents), and Python 3.13 then skips them. Keep the virtual environment outside those folders.
- **`claude: command not found`.** Install Claude Code and sign in once by running `claude`.
- **Codex refuses to start.** It needs `--allow-paid`, a spend cap and a separate Codex home folder; see [Codex CLI](#codex-cli).
- **Many runs end with an error.** Usually a rate limit. Run the same command again later: finished runs are kept and only the failed ones are retried.

## Use

| Do this | To |
| --- | --- |
| `fittingroom audit --skills .claude/skills --mcp-tools tools.json` | Check your collection for free |
| `fittingroom requests freeze requests.json` | Lock your requests with a fingerprint, so every result is tied to the exact requests |
| `fittingroom run ... --dry-run` | See the plan and what it will cost. Nothing runs |
| `fittingroom run ...` | Run it. The same command resumes after a stop |
| `fittingroom report runs/first` | Build the report in `runs/first/report/` |
| `fittingroom requests generate --skills .claude/skills --out requests.json` | Draft requests from your descriptions, if you have none. Edit them before freezing |
| `fittingroom mcp-snapshot --config .mcp.json --out tools.json --yes-run-servers` | Save your MCP servers' tool definitions. This starts the servers |
| `/fitting-room` in Claude Code | The same, guided. Copy `skill/fitting-room/` into `~/.claude/skills/` first |

A full run with Claude Code and Haiku:

```bash
fittingroom run --skills .claude/skills --mcp-tools tools.json --requests requests.frozen.json \
  --adapter claude-code --model haiku --conditions alone,full --out runs/first
fittingroom report runs/first
```

### Writing requests

A requests file lists what a person would type, and the skill or tool that should handle it:

```json
{"requests": [
  {"target": "seo-audit", "text": "Why doesn't my landing page show up on Google?"},
  {"target": "github.create_issue", "text": "Open an issue in acme/webapp saying the login button is broken on Safari."},
  {"kind": "negative", "text": "What is 17 times 23?"}
]}
```

- `target` is a skill name, or `server.tool` for an MCP tool.
- Write requests the way people really ask, and **avoid the skill's own name**: "run an SEO audit" makes it too easy. Fitting Room flags requests that share a word with the name and reports them separately.
- Optional: `accept` lists other skills or tools that also count as right. `"kind": "negative"` marks a request nothing should answer; `"kind": "explicit"`, one that names the skill outright. Both make good checks.
- Three to six requests per skill is a good start. JSON, YAML and CSV all work.

## How it works

For every request, and for each collection size, Fitting Room:

1. Makes a temporary folder with only that set of skills and tools. Names and descriptions are real; skill instructions are replaced by a stand-in.
2. Starts a stand-in MCP server that accepts tool calls and does nothing.
3. Starts your agent once with the request, isolated from your own settings. For Claude Code that is `claude -p "<request>" --model haiku --max-turns 4` plus isolation flags.
4. Saves everything the agent printed, then deletes the folder.

A run counts as a pick if the agent called the right skill or tool before it stopped. Your own `~/.claude` setup and skills are never touched.

## The report

One page, `report/index.html`, that opens offline:

- **The answer.** How often the agent picked the right one alone and with everything installed, and how many requests got worse.
- **One chart.** Skills and MCP tools, alone and with everything installed.
- **Skill by skill.** A forest plot of how much each skill and tool changed on its own requests, biggest drop first, with 95% intervals.
- **Picked less often with everything installed.** The skills and tools that lost out, and what the agent did instead, often a look-alike.
- **Missed even when installed alone.** Descriptions that do not match how people ask.
- **The requests behind these numbers.** For each one that lost out: its description, every request, a mark for alone and for everything installed, and what the agent did instead, with a link to the raw log.
- **What the agent did when it missed.** Picked another skill or tool, used only its built-in tools, ran out of turns, or answered without any tool.
- **Quick checks.** What the free audit found.
- **Details, folded.** Every number with 95% intervals, every skill, how runs ended, cost, versions and hashes, method and limits, and every run with a link to its raw log.

Next to it are `summary.json` and CSV tables of everything.

The numbers come from plain Python, with no model involved. A detector lists each skill or tool call with its line number in the raw log. Intervals come from resampling the requests 2,000 times with a fixed seed, or from a Wilson interval when every run agrees. Before writing, `report` re-reads every raw log and lists any run whose score no longer matches. The [guide](docs/guide.md) has every rule.

## Agents

### Claude Code

```bash
fittingroom run ... --adapter claude-code --model haiku
```

Each run is `claude -p` with `--setting-sources project --strict-mcp-config --no-session-persistence`, so your own settings, memory and MCP servers stay out. A pick is a `Skill` call or an `mcp__<server>__<tool>` call. It runs on your Claude plan.

### Codex CLI

```bash
fittingroom run ... --adapter codex --codex-home ~/codex-test-home --allow-paid --max-spend-usd 5
```

Skills go in `.agents/skills/`. Codex has no skill call to watch, so a skill counts as picked when Codex reads its `SKILL.md`. Codex bills your OpenAI key per token, so it only runs with `--allow-paid` and a cap. Use an empty folder as `--codex-home` and log it in with your key (`codex login --with-api-key`).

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

## Cost

| Agent | Who pays | Per run (list price) |
| --- | --- | --- |
| Audit, demo stand-in | nobody | free |
| Claude Code with Haiku | your Claude plan | about $0.002 to $0.009 |
| Claude Code with Sonnet | your Claude plan | about $0.03 to $0.14 |
| Codex CLI | your OpenAI key | about $0.20 to $0.35 |
| Your own agent | your API account | what your calls cost |

The demo, 120 runs with Haiku, came to $0.45 at list price and took about 7 minutes. The dry run prints the estimate for your plan before anything starts.

## Safe and light

- **Skills never run.** The agent sees their names and descriptions; their instructions are replaced by a stand-in.
- **MCP servers never run.** A small stand-in server answers with the real tool definitions and a neutral result.
- **Your setup is not touched.** Each run gets a fresh, empty folder and flags that keep your settings, memory and servers out.
- **No surprise bills.** Per-token agents need `--allow-paid` and an explicit cap; the cap reserves each run's cost before starting it.
- **Clean logs.** Raw logs have secrets redacted, your home folder replaced by `~`, and your own name and email replaced by `<user>`. (Claude Code tells the model your account email, and an agent drafting an issue may sign it with your name.)
- **Light.** Plain Python 3.9+, one dependency (PyYAML), no model calls of its own.

## Limitations

- It measures whether the agent picked the right skill or tool, not whether the answer was good.
- It counts only what happens within the turn limit, which is recorded with every run.
- In Codex, a pick is inferred from reading `SKILL.md`, and that has been checked on a handful of real runs only.
- Runs happen in an empty folder, so requests that mention files refer to files that do not exist.
- Results hold for the model, harness version and collection you tested. The intervals cover these requests, not others.

## The study behind it

Fitting Room grew out of [A Closet Full of Skills and Nothing to Wear](https://galinaalperovich.github.io/closet-full-of-skills/) ([code and data](https://github.com/galinaalperovich/closet-full-of-skills)). There, Claude Haiku picked the right skill 78% of the time when it was installed alone, and 16% with 1,020 skills installed. `scripts/import_closet.py` and `scripts/import_closet_mcp.py` turn the study's records into Fitting Room run folders, and the tests check that the published numbers come out exactly.

## Development

Plain Python, no build step.

```
src/fittingroom/
  cli.py               the fittingroom command
  catalog.py           skills and MCP tool definitions
  audit.py             the free static check
  requests.py          load, draft, flag and freeze requests
  runner.py            collection sizes, isolation, resume, spend cap
  workspace.py         stand-in skills; stub_mcp_server.py, the stand-in MCP server
  adapters/            claude_code.py, codex.py, custom.py (and the demo stand-in)
  score.py             was the target picked, and if not, what happened
  analysis.py          rates, paired changes, intervals
  verify.py            re-reads every raw log
  report.py            the HTML page, JSON and CSV
skill/fitting-room/    the /fitting-room command for Claude Code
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
