# Changelog

## 0.2.0 (2026-11-27)

- **`fittingroom listing`**: a free check of the skill list your harness actually sends to its model, with no model called. Each skill is *described*, *description cut*, *name only* or *not listed*.
- **Runs capture the listing first**, and the report says whether a missed skill had been shown at all.
- **"What to try"**: one suggestion per skill that lost out, chosen from what the runs and the listing show.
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
