#!/usr/bin/env python3
"""Build the inputs of the demo in demo-report/: a collection of 30 skills and 30 MCP tools, with
6 requests for each of 20 targets, all taken from the closet-full-of-skills study.

    python3 scripts/build_demo.py <closet-full-of-skills dir> <skills pool dir> demo-report/inputs

<skills pool dir> is a folder of skill folders with SKILL.md (the study's 1,020-skill environment,
built by its build.py from repositories at pinned commits; skills there are name + description only).

The collection mimics a real setup: skills come from six MIT-licensed skill repositories, and
MCP tools from seven servers. Ten skills and ten tools are targets; the other 20 of each are
siblings from the same repositories and servers, so some of them look alike on purpose
(tdd and test-driven-development, grill-me and interview-me, animate and animation-performance).
Requests are the study's own: all six written for each target.
"""
import json
import os
import re
import sys

SKILLS = {  # repository -> (targets, fillers); all MIT-licensed
    "mattpocock/skills": (["tdd", "diagnosing-bugs", "grill-me"], ["handoff", "teach"]),
    "obsidianmd/obsidian-skills": (["obsidian-markdown", "json-canvas"], ["defuddle"]),
    "blader/humanizer": (["humanizer"], []),
    "addyosmani/agent-skills": (["security-and-hardening"],
                                ["code-review-and-quality", "test-driven-development", "frontend-ui-engineering",
                                 "spec-driven-development", "doubt-driven-development", "interview-me"]),
    "emilkowalski/skills": (["animate"], ["animation-performance", "review-animations", "apple-design", "remove-animations"]),
    "coreyhaines31/marketingskills": (["seo-audit", "copywriting"],
                                      ["ab-testing", "cold-email", "marketing-ideas", "product-marketing", "onboarding",
                                       "churn-prevention", "public-relations"]),
}
TOOLS = {  # server -> (targets, fillers)
    "github": (["create_issue", "create_pull_request", "search_code", "list_notifications"],
               ["add_issue_comment", "create_branch", "get_file_contents", "list_pull_requests", "search_issues",
                "search_repositories", "list_issues", "merge_pull_request"]),
    "filesystem": (["directory_tree"], ["read_file", "search_files", "list_directory", "write_file"]),
    "git": (["git_log"], ["git_status", "git_diff", "git_commit", "git_show"]),
    "fetch": (["fetch"], []),
    "wikipedia": (["get_summary"], ["search_wikipedia", "get_article"]),
    "yahoo-finance": (["get_current_stock_price"], ["get_stock_price_by_date", "get_news"]),
    "youtube-transcript": (["get_transcript"], []),
}
PER_TARGET = 6


def frontmatter(path):
    text = open(path, encoding="utf-8").read()
    m = re.match(r"^---\n(.*?)\n---", text, re.S)
    if not m:
        raise SystemExit("no frontmatter in %s" % path)
    return m.group(1)


def main(closet, pool, out):
    os.makedirs(os.path.join(out, "skills"), exist_ok=True)
    prompts = json.load(open(os.path.join(closet, "skills", "prompts.json") if os.path.exists(os.path.join(closet, "skills", "prompts.json")) else os.path.join(closet, "prompts.json"), encoding="utf-8"))
    by_name = {k.split(":")[1]: v for k, v in prompts.items()}
    requests, sources = [], []

    for repo, (targets, fillers) in SKILLS.items():
        for name in targets + fillers:
            fm = frontmatter(os.path.join(pool, name, "SKILL.md"))
            d = os.path.join(out, "skills", name)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "SKILL.md"), "w", encoding="utf-8") as fh:
                fh.write("---\n%s\n---\n\nFrom https://github.com/%s (MIT). Only the name and description are used; "
                         "Fitting Room replaces the body with a stand-in during runs.\n" % (fm, repo))
            sources.append({"component": "skill:" + name, "source": "https://github.com/" + repo, "license": "MIT",
                            "role": "target" if name in targets else "filler"})
        for name in targets:
            for text in by_name[name][:PER_TARGET]:
                requests.append({"target": name, "text": text})

    inv = json.load(open(os.path.join(closet, "mcp", "tools_inventory.json"), encoding="utf-8"))
    mcp_targets = json.load(open(os.path.join(closet, "mcp", "mcp_targets.json"), encoding="utf-8"))
    tools = {}
    for server, (targets, fillers) in TOOLS.items():
        defs = {t["name"]: t for t in inv[server]}
        tools[server] = [defs[n] for n in targets + fillers]
        for n in targets + fillers:
            sources.append({"component": "tool:%s.%s" % (server, n), "source": "closet-full-of-skills/mcp/tools_inventory.json "
                            "(see its THIRD_PARTY.md)", "role": "target" if n in targets else "filler"})
        for n in targets:
            spec = mcp_targets["%s.%s" % (server, n)]
            for text in spec["prompts"][:PER_TARGET]:
                requests.append({"target": "%s.%s" % (server, n), "text": text, "accept": spec["accept"]})

    with open(os.path.join(out, "mcp_tools.json"), "w", encoding="utf-8") as fh:
        json.dump(tools, fh, indent=1)
    with open(os.path.join(out, "requests.json"), "w", encoding="utf-8") as fh:
        json.dump({"requests": requests}, fh, indent=1)
    with open(os.path.join(out, "sources.json"), "w", encoding="utf-8") as fh:
        json.dump(sources, fh, indent=1)
    n_sk = sum(len(t) + len(f) for t, f in SKILLS.values())
    n_tl = sum(len(t) + len(f) for t, f in TOOLS.values())
    print("%d skills, %d MCP tools, %d requests -> %s" % (n_sk, n_tl, len(requests), out))


if __name__ == "__main__":
    main(*sys.argv[1:4])
