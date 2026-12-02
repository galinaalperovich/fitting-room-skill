# Changelog

## 0.4.0 (2026-12-02)

Isolation fixes found while re-running the study behind the tool. If you ran Fitting Room from inside Claude Code or the Claude desktop app, which is how its skill runs it, re-run: earlier results were made in that session's environment.

- **Runs start from a plain-terminal environment.** A `claude -p` started by a Claude session or the desktop app inherits variables that give it extra built-in skills and tools, some signed in as you. Fitting Room now passes on only what a terminal provides, plus credentials. `--inherit-env` restores the old behaviour.
- **Run folders are never inside a project.** If the temp folder sits in a git repository or below a `CLAUDE.md` / `AGENTS.md`, another one is used, or the run stops with instructions.
- **A run without a memory folder of its own is an infrastructure failure**, not a result.
- **Raw logs lose account data**: usage-limit events, and the result of any call that lists or reads your artifacts.
- **Skill files are written in a shuffled order**, so an agent that searches the folder does not see the tested skills first.
- **`--claude-effort LEVEL`** passes `--effort` to Claude Code; the configuration name records it.
- **Auto-update is off during runs**, so one harness version serves a whole run set.
- **Reading a skill's file with `Read` is recorded** (`skill_files_read`) and, as before, not counted as selecting the skill.
- The demo report was recorded with 0.3.0, from the desktop app's environment; its listings therefore include four built-in skills a terminal user does not have.

## 0.3.0 (2026-11-30)

Fixes from an outside review. The demo numbers change; nothing had to be re-run.

- **Extra runs no longer enter the rates.** The runs `--confirm-flips` adds for requests whose first result changed are chosen by outcome, and mixing them in pulled the result toward no change (on the demo, skills showed −19 points instead of −23). Every rate now uses the planned runs only; the extra runs are reported as a stability check (held / reversed / did not show again).
- **One metric everywhere.** The headline, chart, per-skill rows, lists, at-risk flags and exports all use the same request-weighted rates on the same paired cohort, so rates always subtract to the change shown next to them.
- **Run status first.** The report opens with complete / partial / no comparison, planned runs done, requests in the comparison and logs re-checked. With no request run in every setup it shows no comparison; a missing raw log means "not fully verified".
- **Invocation settings kept.** Stand-in skills keep `disable-model-invocation`, `user-invocable` and Codex `agents/openai.yaml` invocation policy. Skills set to run only when called by name are listed as not tested.
- **Honest intervals.** When every run agrees, the Wilson interval uses the number of requests, not runs. A change where every request moved the same way shows "not estimable" instead of a zero-width interval.
- **Spend budget, not a hard cap.** `--max-spend-usd` is described as what it is: no run starts unless its estimate fits; runs in flight can end slightly above it. Runs that report no cost are charged at their estimate.
- **Next steps, not diagnoses.** Each card says what was seen (with counts), a possible reason and the next test. A single look-alike pick no longer leads to "keep one".
- **Accepted alternatives** are counted and marked when a run was right through `accept` rather than the named target.
- **A shorter report.** Arrow charts (red down, green up) for the answer and every skill, "What the agent did" right after the answer, one folded row per skill that lost out, and everything else under Details. Chart tooltips work with the keyboard and touch.
- **`fittingroom status RUN_DIR`** shows how far a run has got.
- **The skill** picks the harness once and uses it in every command, works for Codex-only users without Claude, focuses one-skill questions on that skill, and checks progress with `status` instead of being told not to poll.
- **Install as a Claude Code plugin** from this repository's marketplace; the skill moved to `skills/fitting-room/`.
- README and one pager no longer claim that every added skill hurts the others; the demo notes are generated from the report's summary.

## 0.2.0 (2026-11-27)

- **`fittingroom listing`**: a free check of the skill list your harness actually sends to its model, with no model called. Each skill is *described*, *description cut*, *name only* or *not listed*.
- **Runs capture the listing first**, and the report says whether a missed skill had been shown at all.
- **"What to try"** (replaced in 0.3.0 by seen / possible reason / next test): one suggestion per skill that lost out, chosen from what the runs and the listing show.
- **Extra runs where it matters**: a request whose first result differs between alone and full is run twice more in both setups (`--confirm-flips`, default 2).
- **`--installed claude-code|codex`** collects this project's, your personal and your plugins' skills.
- **`--listing-budget`** raises the skill listing budget (Claude Code characters, Codex tokens).
- **Claude Code usage record**: with `CLAUDE_CODE_OAUTH_TOKEN` set, every run gets its own copy; otherwise the counts are saved first and `fittingroom usage restore` puts them back.
- **Defaults**: 8 turns, Codex web search off, six drafted requests per skill. `--preset closet-study` gives the settings of the study the tool came from.
- **Audit**: uses the measured Claude Code listing limit (about 30,000 characters) instead of an estimate from the documented 1%.
- **Report**: a skill-by-skill forest plot sorted by the drop, and a card per skill with every request.
- README, guide and the `/fitting-room` skill rewritten for people new to the tool; the skill works in Codex too.
- The demo was re-run: 120 requests, 8 turns, extra runs for changed requests.

## 0.1.0 (2026-11-23)

First version: static audit, frozen requests, runs with Claude Code, Codex CLI or a Python agent, an HTML report with every number traced to a raw log.
