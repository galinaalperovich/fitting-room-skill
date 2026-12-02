<div align="center">

<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/hero-dark.png">
    <img alt="Fitting Room. Try your skills on before your agent has to. Installing more skills and MCP tools can change which one your agent picks. Fitting Room measures that on your own collection. Claude Code, Codex or your own agent; no model of its own; one dependency; every number traced to a log line." src="docs/hero-light.png">
  </picture>
</h1>

**You keep installing skills and MCP tools. Does your agent still pick the right one?**<br>
Fitting Room tests every skill and tool alone and inside your full collection, and shows which ones get lost.<br>
In my demo, `tdd` was picked 5 times out of 6 on its own, and once out of 6 next to the other 59.

[![CI](https://img.shields.io/github/actions/workflow/status/galinaalperovich/fitting-room-skill/test.yml?branch=main&style=flat-square&label=CI)](https://github.com/galinaalperovich/fitting-room-skill/actions/workflows/test.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-555555?style=flat-square)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776AB?style=flat-square)](pyproject.toml)
[![Claude Code · Codex · your agent](https://img.shields.io/badge/agents-Claude%20Code%20%C2%B7%20Codex%20%C2%B7%20yours-bf8a1f?style=flat-square)](#agents)

**[Demo report](https://galinaalperovich.github.io/fitting-room-skill/demo-report/report/) · [Full guide](docs/guide.md) · [The study behind it](https://galinaalperovich.github.io/closet-full-of-skills/)**

<br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/report-dark.png">
  <img src="docs/report-light.png" alt="The top of a Fitting Room report: how often Claude Haiku picked the right skill or tool alone and with all 60 installed, arrows for skills and MCP tools, what the agent did instead, and an arrow per skill." width="860">
</picture>

<sub>The demo: Claude Code with Haiku, 30 skills and 30 MCP tools, 120 requests. <a href="https://galinaalperovich.github.io/fitting-room-skill/demo-report/report/">Open the full report</a>.</sub>

</div>

<br>

## Why

I installed more and more skills and noticed that my agent stopped using some of them. No error, nothing in the logs: it just quietly did the work itself. So I [tested it](https://galinaalperovich.github.io/closet-full-of-skills/), and yes, a skill that works fine on its own can almost disappear in a big collection. Past a certain size the harness even stops showing the descriptions.

Fitting Room is that test, packed for your own setup:

- **Alone, then everything.** The same requests twice: with only the right skill installed, then with your whole collection. The difference is what the crowd costs you.
- **What your agent is shown.** A free check reads the skill list your harness really sends: which skills keep their description and which are reduced to a name.
- **What it did instead.** For each skill that lost out: the requests, what the agent called instead, a link to the raw log, and what to try next.
- **Nothing real happens.** Skills and MCP tools are stand-ins with their real names and descriptions, in an empty folder. No model of its own, one dependency.

## Quick start

```bash
pip install git+https://github.com/galinaalperovich/fitting-room-skill
```

**Two free checks first.** No model is called.

```bash
fittingroom listing --installed claude-code   # what is my agent shown?
fittingroom audit --installed claude-code     # look-alikes, duplicates, vague descriptions
```

```
claude-code listing for 220 installed skills: 235 entries (15 of the harness's own), about 28,992 characters
  described          97
  name only         123  email-security, error-debugging, expense-management, ...
```

Here 123 skills are listed by name only: the agent never sees what they are for.

**Then a real run.** Requests are what a person would type, plus the skill that should handle it.

```bash
fittingroom requests generate --installed claude-code --out requests.json   # drafts; read and edit them
fittingroom requests freeze requests.json --installed claude-code
fittingroom run --installed claude-code --requests requests.frozen.json \
  --adapter claude-code --model haiku --out runs/first --dry-run           # plan and cost; drop --dry-run to start
fittingroom report runs/first                                             # runs/first/report/index.html
```

10 skills with six requests each is about 10 minutes with Haiku, covered by your Claude plan. Every run is isolated for you: a plain-terminal environment (even when the skill starts it from inside Claude Code), a temporary folder outside any project, and a memory folder of its own ([why this matters](docs/guide.md#isolation-notes)). To try the mechanics without any model, run the [mock demo](docs/guide.md#quick-start) first.

A request file looks like this. Write requests the way people ask, without the skill's own name, six per skill:

```json
{"requests": [
  {"target": "seo-audit", "text": "Why doesn't my landing page show up on Google?"},
  {"target": "github.create_issue", "text": "Open an issue in acme/webapp saying the login button is broken on Safari."}
]}
```

## The skill

The `/fitting-room` skill walks your agent through the same steps: free checks first, a dry run before anything costs money.

```
/plugin install fitting-room --marketplace galinaalperovich/fitting-room-skill
```

On older Claude Code: `/plugin marketplace add galinaalperovich/fitting-room-skill`, then `/plugin install fitting-room@fitting-room-skill`. For Codex, copy [`skills/fitting-room/`](skills/fitting-room/) to `~/.codex/skills/`.

## Agents

| Agent | How | Who pays, per run |
| --- | --- | --- |
| Claude Code | `--adapter claude-code --model haiku` | your Claude plan, about $0.002–0.009 with Haiku |
| Codex CLI | `--adapter codex --codex-home <folder> --allow-paid --max-spend-usd 5` | your OpenAI key, about $0.20–0.35 |
| Your own agent | `--adapter custom --agent my_agent.py:run` (examples for [LangGraph](examples/langgraph_agent.py), [Anthropic](examples/anthropic_agent.py), [OpenAI](examples/openai_agent.py)) | your API account |

One thing to know about Claude Code: it counts how often you use each skill, across all your projects, and a pick during a test counts too. Set `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`) to keep the test out of it, or undo it afterwards with `fittingroom usage restore runs/first`. Codex needs a separate, API-key login folder. Details for both are in the [guide](docs/guide.md#adapters).

## Good to know

- It measures whether the agent **picked** the right skill or tool, not whether the answer was good.
- Runs happen in an empty folder, so compare alone with everything, not either with your daily use.
- With six requests per skill, one skill's row is a lead to check, not a measurement. The report says how sure each number is.
- Every number links back to a raw log line, and `report` re-checks every log before it writes.
- Paid agents need `--allow-paid` and a spend budget; a dry run always shows the cost first.
- Logs have keys redacted and your home folder, name and email replaced.

Options, the statistics, isolation and every rule are in the [full guide](docs/guide.md).

## Development

```bash
pip install -e '.[test]'
pytest
```

Plain Python, no model and no network needed for the tests: the detectors are tested on recorded Claude Code and Codex output, the analysis on the study's published data. Cursor, Gemini CLI and OpenCode are not supported yet; an adapter is small, and pull requests are welcome.

## License

[MIT](LICENSE). The demo collection and requests come from MIT-licensed skill repositories and from the closet-full-of-skills study (CC BY 4.0); see [demo-report/README.md](demo-report/README.md).
