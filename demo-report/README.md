# Demo report

**Open [report/index.html](report/index.html)** in a browser. (GitHub shows HTML files as source code; download the folder or clone the repository to see the page.)

## What was tested

One realistic collection: **30 skills and 30 MCP tools** installed together.

- **Skills** from six MIT-licensed repositories: [mattpocock/skills](https://github.com/mattpocock/skills), [obsidianmd/obsidian-skills](https://github.com/obsidianmd/obsidian-skills), [blader/humanizer](https://github.com/blader/humanizer), [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills), [emilkowalski/skills](https://github.com/emilkowalski/skills) and [coreyhaines31/marketingskills](https://github.com/coreyhaines31/marketingskills). Some look alike on purpose, as they do in real setups: `tdd` and `test-driven-development`, `grill-me` and `interview-me`, `animate` and `animation-performance`.
- **MCP tools** from seven servers: GitHub, filesystem, git, fetch, Wikipedia, Yahoo Finance and YouTube transcripts.
- **Requests:** 6 for each of 20 targets (10 skills, 10 tools), 120 in all. They are the requests written for the [closet-full-of-skills](https://github.com/galinaalperovich/closet-full-of-skills) study.
- **Agent:** Claude Code 2.1.328 with Claude Haiku, up to 8 turns per run (Fitting Room 0.2 defaults).
- **Each request ran in two setups:** with only its target installed, and with all 60 installed. The 16 requests whose first result differed between the two setups ran twice more in both. 324 runs in all, about 22 minutes, $1.35 at list price (on a Claude plan).

## Result

The share of requests where the agent picked the right skill or tool (a request with extra runs counts once, by its share of picks):

| | alone | with all 60 installed |
| --- | --- | --- |
| All 120 requests | 79% | 69% |
| 60 skill requests | 63% | 44% |
| 60 MCP tool requests | 94% | 95% |

Request by request, 16 got worse and 3 got better: a change of −9 points (95% interval −15 to −4). The loss is all in skills; MCP tools held up.

- **Two skills collapsed.** `tdd` was picked in 16 of 16 runs alone and in 1 of 16 with everything installed. `grill-me` went from 17 of 18 to 4 of 18. Both have a look-alike in the collection, and the agent sometimes picked it instead (`test-driven-development`, `interview-me`), but mostly it did the work with its own tools.
- **Three skills were weak even alone:** `animate` (1 of 6 runs), `security-and-hardening` (2 of 8) and `humanizer` (3 of 8). Their descriptions do not match how these requests were worded.
- **Not a cut listing.** With all 60 installed, Claude Code's skill list had 45 entries (the 30 skills and 15 of its own), every one with its description. Every miss happened with the description in view.
- **Most misses were the agent's own tools.** With everything installed, 57 of the 66 missed runs used only built-in tools, usually Glob and Grep looking for code the request mentions. The test folder is empty, so in a real project the agent may behave differently; the comparison between the two setups still holds, because both are empty.

All 324 runs were re-checked against their raw logs.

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
