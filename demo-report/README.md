# Demo report

**Open [report/index.html](report/index.html)** in a browser. (GitHub shows HTML files as source code; download the folder or clone the repository to see the page.)

## What was tested

One realistic collection: **30 skills and 30 MCP tools** installed together.

- **Skills** from six MIT-licensed repositories: [mattpocock/skills](https://github.com/mattpocock/skills), [obsidianmd/obsidian-skills](https://github.com/obsidianmd/obsidian-skills), [blader/humanizer](https://github.com/blader/humanizer), [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills), [emilkowalski/skills](https://github.com/emilkowalski/skills) and [coreyhaines31/marketingskills](https://github.com/coreyhaines31/marketingskills). Some look alike on purpose, as they do in real setups: `tdd` and `test-driven-development`, `grill-me` and `interview-me`, `animate` and `animation-performance`.
- **MCP tools** from seven servers: GitHub, filesystem, git, fetch, Wikipedia, Yahoo Finance and YouTube transcripts.
- **Requests:** 3 for each of 20 targets (10 skills, 10 tools), 60 in all. They are the requests written for the [closet-full-of-skills](https://github.com/galinaalperovich/closet-full-of-skills) study.
- **Agent:** Claude Code 2.1.328 with Claude Haiku, up to 4 turns per run.
- **Each request ran twice:** with only its target installed, and with all 60 installed. 120 runs, $0.45 at list price (on a Claude plan).

## Result

| | alone | with all 60 installed |
| --- | --- | --- |
| All requests | 87% (52 of 60) | 72% (43 of 60) |
| Skills | 80% (24 of 30) | 53% (16 of 30) |
| MCP tools | 93% (28 of 30) | 90% (27 of 30) |

Request by request, 9 got worse and none got better. Skills lost out much more than MCP tools: six skills (among them `tdd` and `security-and-hardening`) and one MCP tool were picked less often with everything installed. When the agent missed a skill, it mostly searched the empty folder with its own tools (Glob, Grep) instead. All 120 runs were re-checked against their raw logs.

These are 3 requests per target, so single rows are noisy; the report gives 95% intervals for every number. The runs used a 4-turn limit, the default at the time; it is now 8.

With all 60 installed, Claude Code's skill list had 45 entries (the 30 skills and 15 of its own), every one with its description. So none of these misses comes from a cut listing. That check (`run/listing.json`) was captured after the runs, with the same command and collection; `fittingroom run` now does it before the first run.

## What is in this folder

| Path | What |
| --- | --- |
| `report/` | The report page, `summary.json` and CSV tables |
| `run/` | Everything the report is computed from: one raw log per run (`run/raw/`), one scored line per run (`run/runs.jsonl`), the plan, the frozen requests and the collection |
| `inputs/` | The collection (`skills/`, `mcp_tools.json`), the requests and where each component came from (`sources.json`) |

## How it was made

```bash
python3 scripts/build_demo.py ../closet-full-of-skills <the study's 1,020-skill folder> demo-report/inputs
fittingroom requests freeze demo-report/inputs/requests.json
fittingroom run --skills demo-report/inputs/skills --mcp-tools demo-report/inputs/mcp_tools.json \
  --requests demo-report/inputs/requests.frozen.json --adapter claude-code --model haiku \
  --conditions alone,full --parallel 3 --max-spend-usd 2 --out demo-report/run
fittingroom report demo-report/run --out demo-report/report
```

## Licences

Skill names and descriptions belong to their authors, under the MIT licences of the repositories above; only names and descriptions are included, never skill bodies. MCP tool definitions come from the study's tool inventory: GitHub's own server (MIT) and the other six servers as packaged by LiveMCPBench (Apache-2.0); see the study's [THIRD_PARTY.md](https://github.com/galinaalperovich/closet-full-of-skills/blob/main/THIRD_PARTY.md). The requests are from the study (CC BY 4.0).
