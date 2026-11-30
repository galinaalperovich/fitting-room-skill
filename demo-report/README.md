# Demo report

**[Open the report](https://galinaalperovich.github.io/fitting-room-skill/demo-report/report/)** in your browser, or open [report/index.html](report/index.html) from a clone.

## What was tested

One realistic collection: **30 skills and 30 MCP tools** installed together.

- **Skills** from six MIT-licensed repositories: [mattpocock/skills](https://github.com/mattpocock/skills), [obsidianmd/obsidian-skills](https://github.com/obsidianmd/obsidian-skills), [blader/humanizer](https://github.com/blader/humanizer), [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills), [emilkowalski/skills](https://github.com/emilkowalski/skills) and [coreyhaines31/marketingskills](https://github.com/coreyhaines31/marketingskills). Some look alike on purpose, as they do in real setups: `tdd` and `test-driven-development`, `grill-me` and `interview-me`, `animate` and `animation-performance`.
- **MCP tools** from seven servers: GitHub, filesystem, git, fetch, Wikipedia, Yahoo Finance and YouTube transcripts.
- **Requests:** 6 for each of 20 targets (10 skills, 10 tools), 120 in all. They are the requests written for the [closet-full-of-skills](https://github.com/galinaalperovich/closet-full-of-skills) study.
- **Agent:** Claude Code 2.1.328 with Claude Haiku, up to 8 turns per run (Fitting Room defaults).
<!-- generated:setup -->
- **Each request ran in two setups:** with only its target installed, and with all 60 installed, once each (240 planned runs). The 21 requests whose first result differed between the two setups ran 2 more times in both, as a stability check (84 extra runs, kept out of the rates). 324 runs in all, about 22 minutes, $1.35 at list price (on a Claude plan).
<!-- /generated -->

## Result

<!-- generated:result -->
The share of requests where the agent picked the right skill or tool, from the planned runs:

| | alone | with all 60 installed | change, points (95% interval) |
| --- | --- | --- | --- |
| All 120 requests | 78% | 68% | −11 (−18 to −4) |
| 60 skill requests | 63% | 40% | −23 (−37 to −10) |
| 60 MCP tool requests | 93% | 95% | +2 (0 to +5) |

Request by request, 17 got worse and 4 got better. The drop is in skills; MCP tools did not drop.

- **Stability check.** Of the 21 requests whose first result changed, the change held on the extra runs in 15, reversed in 2, and did not show in 4.
- **Clear drops:** `grill-me` (6/6 → 0/6 runs) and `tdd` (6/6 → 1/6 runs). Both have a look-alike in the collection (`test-driven-development`, `interview-me`); with everything installed the agent picked a look-alike in 1 of their missed runs and otherwise did the work with its own tools.
- **Smaller drops** with intervals that include no change: `diagnosing-bugs` (4/6 → 2/6), `security-and-hardening` (2/6 → 1/6), `seo-audit` (6/6 → 5/6). With six requests a skill, these are leads to check.
- **Weak even alone:** `animate` (1 of 6 runs), `humanizer` (1 of 6 runs), `security-and-hardening` (2 of 6 runs). The runs do not say why; the report's request cards list what the agent did instead.
- **Not a cut listing.** With all 60 installed, Claude Code's skill list had 45 entries (the 30 skills and 15 of its own), 45 with a description. Every tested skill was shown with its description.
- **Most misses were the agent's own tools.** With everything installed, 33 of the 39 missed planned runs used only built-in tools, usually Glob and Grep looking for code the request mentions. The test folder is empty, so in a real project the agent may behave differently; the comparison between the two setups still holds, because both are empty.

All 324 runs were re-checked against their raw logs: 324 match.
<!-- /generated -->

## What is in this folder

| Path | What |
| --- | --- |
| `report/` | The report page, `summary.json` and CSV tables |
| `run/` | Everything the report is computed from: one raw log per run (`run/raw/`), one scored line per run (`run/runs.jsonl`), the plan, the frozen requests and the collection |
| `inputs/` | The collection (`skills/`, `mcp_tools.json`), the requests and where each component came from (`sources.json`) |

## How it was made

```bash
python3 scripts/build_demo.py ../closet-full-of-skills <the study's 1,020-skill folder> demo-report/inputs
fittingroom requests freeze demo-report/inputs/requests.json --skills demo-report/inputs/skills --mcp-tools demo-report/inputs/mcp_tools.json
fittingroom run --skills demo-report/inputs/skills --mcp-tools demo-report/inputs/mcp_tools.json \
  --requests demo-report/inputs/requests.frozen.json --adapter claude-code --model haiku \
  --parallel 3 --max-spend-usd 3 --out demo-report/run
fittingroom report demo-report/run --out demo-report/report
```

## Licences

Skill names and descriptions belong to their authors, under the MIT licences of the repositories above; only names and descriptions are included, never skill bodies. MCP tool definitions come from the study's tool inventory: GitHub's own server (MIT) and the other six servers as packaged by LiveMCPBench (Apache-2.0); see the study's [THIRD_PARTY.md](https://github.com/galinaalperovich/closet-full-of-skills/blob/main/THIRD_PARTY.md). The requests are from the study (CC BY 4.0).
