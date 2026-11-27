"""Static audit of a skill collection and MCP tool definitions. No model calls, no third-party code.

Every number is a character count or a characters/4 token estimate, so it can be checked by hand.
The harness limits below are the documented ones (sources and dates in HARNESS_LIMITS); they are
parameters, because both harnesses change them between releases.
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from typing import Dict, List, Optional

from .catalog import Catalog, canonical_json, claude_mcp_name

CHARS_PER_TOKEN = 4  # rough, model-independent; labelled "≈ tokens (chars/4)" everywhere

HARNESS_LIMITS = {
    "claude-code": {
        "context_window_tokens": 200_000,
        "listing_budget_pct": 1.0,          # documented: 1% of the context window
        # Measured with `fittingroom listing` on Claude Code 2.1.328 (Haiku and Sonnet): the whole listing is
        # capped near 30,000 characters, of which the harness's own skills take about 5,600.
        "listing_budget_chars": 24_000,
        "description_cap_chars": 1536,      # description + when_to_use, per skill
        "overflow": "descriptions of the least-used skills are dropped; names stay listed",
        "source": "https://code.claude.com/docs/en/skills.md (checked 2026-11-20)",
    },
    "codex": {
        "context_window_tokens": 272_000,   # assumption for the default model; pass --codex-context-window
        "listing_budget_pct": 2.0,          # 2% of the context window ...
        "listing_max_tokens": 10_000,       # ... but at most 10,000 tokens
        "overflow": "descriptions are shortened first, then omitted",
        "source": "https://learn.chatgpt.com/docs/build-skills (checked 2026-11-20)",
    },
}

# Built-in skill names reported by Claude Code 2.1.328 in the study (a name clash shadows or is shadowed).
CLAUDE_CODE_BUILTIN_SKILLS = {
    "deep-research", "design", "slides", "design-sync", "dataviz", "artifact-diagramming", "whiteboard",
    "artifact-capabilities", "update-config", "verify", "debug", "code-review", "simplify", "batch",
    "fewer-permission-prompts", "doctor", "loop", "schedule", "claude-api", "workflow-authoring", "run",
    "run-skill-generator", "plugin-authoring", "init", "security-review"}

TRIGGER_RE = re.compile(
    r"\b(when|whenever|use (?:this|it|for|to|if|on|with)|trigger(?:s|ed)?|if the user|for requests?|"
    r"invoke|asks? (?:to|for|about)|wants? to)\b", re.I)
NAME_SPEC = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
STOP = set("""a an the and or of to for in on with when use this that is are be as by it you your from at any all not
if using used can will into via e g etc skill skills user users tool tools also such more most other them their they
should would which what who how its has have had was were been do does done new one two get set make""".split())


def tokens_of(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) > 2}


def est_tokens(chars: int) -> int:
    return (chars + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN


# --------------------------------------------------------------------------- per-skill checks
def skill_issues(s, cap: int) -> List[str]:
    out = []
    if s.frontmatter_error:
        out.append("frontmatter: " + s.frontmatter_error)
    if not s.description:
        out.append("no-description")
    else:
        if len(s.description) > 1024:
            out.append("description-over-1024-chars (Agent Skills spec limit)")
        if len(s.listing_text) > cap:
            out.append("listing-text-over-%d-chars (Claude Code truncates)" % cap)
        if len(s.description) < 40:
            out.append("description-under-40-chars (vague)")
        if not TRIGGER_RE.search(s.listing_text):
            out.append("no-when-to-use-wording")
    if not NAME_SPEC.match(s.name) or len(s.name) > 64:
        out.append("name-not-spec (lowercase letters, digits, hyphens, <=64)")
    if s.folder and s.name != s.folder:
        out.append("name-differs-from-folder")
    if s.name in CLAUDE_CODE_BUILTIN_SKILLS:
        out.append("name-clashes-with-claude-code-builtin")
    return out


# --------------------------------------------------------------------------- budgets
def claude_listing(skills, limits) -> dict:
    cap = limits["description_cap_chars"]
    entries = [(len(s.name), min(cap, len(s.listing_text))) for s in skills]
    # one entry is "- name: description\n": count 4 chars of punctuation per entry
    total = sum(n + d + 4 for n, d in entries)
    budget = int(limits.get("listing_budget_chars") or
                 limits["context_window_tokens"] * limits["listing_budget_pct"] / 100 * CHARS_PER_TOKEN)
    res = {"listing_chars": total, "listing_tokens_est": est_tokens(total), "budget_chars": budget,
           "budget_tokens_est": est_tokens(budget), "fits": total <= budget,
           "descriptions_truncated_by_cap": sum(1 for s in skills if len(s.listing_text) > cap),
           "overflow_rule": limits["overflow"], "source": limits["source"],
           "context_window_tokens": limits["context_window_tokens"]}
    if total > budget:
        # Which descriptions go depends on usage history, so give the range: fewest dropped if the
        # longest go first, most dropped if the shortest go first.
        desc = sorted(d for _, d in entries)
        def n_to_drop(order):
            t, k = total, 0
            for d in order:
                if t <= budget:
                    break
                t -= d; k += 1
            return k if t <= budget else len(order)
        res["descriptions_dropped_min"] = n_to_drop(list(reversed(desc)))
        res["descriptions_dropped_max"] = n_to_drop(desc)
        names_only = sum(n + 4 for n, _ in entries)
        res["names_alone_fit"] = names_only <= budget
    return res


def codex_listing(skills, limits) -> dict:
    entries = [(len(s.name), len(s.listing_text)) for s in skills]
    total = sum(n + d + 4 for n, d in entries)
    budget_tok = min(int(limits["context_window_tokens"] * limits["listing_budget_pct"] / 100), limits["listing_max_tokens"])
    budget = budget_tok * CHARS_PER_TOKEN
    res = {"listing_chars": total, "listing_tokens_est": est_tokens(total), "budget_tokens": budget_tok,
           "budget_chars_est": budget, "fits": total <= budget, "overflow_rule": limits["overflow"],
           "source": limits["source"], "context_window_tokens": limits["context_window_tokens"]}
    if total > budget and skills:
        room = budget - sum(n + 4 for n, _ in entries)
        res["avg_description_chars_if_shortened_evenly"] = max(0, room // len(skills))
        res["names_alone_fit"] = room >= 0
    return res


# --------------------------------------------------------------------------- look-alikes
def lookalike_pairs(docs: Dict[str, str], threshold: float = 0.5, min_union: int = 6,
                    skip_same_server: bool = True, limit: int = 200) -> List[dict]:
    """Pairs of components whose description word sets overlap (Jaccard >= threshold).

    Same method as the study's weight.py (words > 2 chars, stopwords removed), with an inverted
    index; words present in more than half of the documents (or 400) are ignored as candidates.
    """
    ids = sorted(docs)
    T = [tokens_of(docs[i]) for i in ids]
    inv = defaultdict(list)
    for k, ts in enumerate(T):
        for w in ts:
            inv[w].append(k)
    cap = max(2, min(400, len(ids) // 2 + 1))
    shared = Counter()
    for w, ks in inv.items():
        if len(ks) > cap:
            continue
        for a in range(len(ks)):
            for b in range(a + 1, len(ks)):
                shared[(ks[a], ks[b])] += 1
    out = []
    for (a, b), c in shared.items():
        u = len(T[a] | T[b])
        if u < min_union:
            continue
        j = c / u
        if j < threshold:
            continue
        ia, ib = ids[a], ids[b]
        if skip_same_server and ia.startswith("tool:") and ib.startswith("tool:") and \
                ia.split(":", 1)[1].split(".")[0] == ib.split(":", 1)[1].split(".")[0]:
            continue
        common = sorted(T[a] & T[b])
        out.append({"a": ia, "b": ib, "jaccard": round(j, 3), "shared_words": common[:12]})
    out.sort(key=lambda r: (-r["jaccard"], r["a"], r["b"]))
    return out[:limit]


# --------------------------------------------------------------------------- main entry
def run_audit(catalog: Catalog, mcp_config: Optional[Dict[str, dict]] = None,
              claude_window: Optional[int] = None, codex_window: Optional[int] = None,
              lookalike_threshold: float = 0.5) -> dict:
    cl = dict(HARNESS_LIMITS["claude-code"]); cx = dict(HARNESS_LIMITS["codex"])
    if claude_window:
        cl["context_window_tokens"] = claude_window
    if codex_window:
        cx["context_window_tokens"] = codex_window
    skills = catalog.skills

    per_skill = []
    for s in skills:
        per_skill.append({"id": s.id, "name": s.name, "path": s.path, "listing_chars": len(s.listing_text),
                          "has_when_to_use_field": bool(s.when_to_use), "issues": skill_issues(s, cl["description_cap_chars"])})
    issue_counts = Counter(i.split(" (")[0].split(":")[0] for r in per_skill for i in r["issues"])

    # MCP definitions
    per_server = []
    tool_tok = 0
    for server, ts in sorted(catalog.servers().items()):
        chars = sum(len(canonical_json(t.definition())) for t in ts)
        tool_tok += est_tokens(chars)
        per_server.append({"server": server, "tools": len(ts), "definition_chars": chars, "definition_tokens_est": est_tokens(chars),
                           "largest": sorted(((t.name, len(canonical_json(t.definition()))) for t in ts), key=lambda x: -x[1])[:3]})
    cfg_servers = sorted(mcp_config or {})
    no_defs = [s for s in cfg_servers if s not in catalog.servers()]
    claude_names = Counter(claude_mcp_name(t.server, t.name) for t in catalog.tools)

    docs = {s.id: s.name.replace("-", " ") + " " + s.listing_text for s in skills}
    docs.update({t.id: t.name.replace("_", " ") + " " + t.description for t in catalog.tools})
    pairs = lookalike_pairs(docs, threshold=lookalike_threshold)

    return {
        "schema": "fittingroom.audit/1",
        "inputs": {"skill_roots": catalog.skill_roots, "tool_files": catalog.tool_files, "mcp_config_servers": cfg_servers,
                   "catalog_sha256": catalog.manifest()["sha256"]},
        "method": {"token_estimate": "characters / %d" % CHARS_PER_TOKEN,
                   "lookalike": "Jaccard overlap of description words (>2 chars, stopwords removed) >= %.2f, union >= 6 words" % lookalike_threshold,
                   "trigger_wording_regex": TRIGGER_RE.pattern},
        "skills": {"skill_files": len(catalog.all_skill_files), "unique_skills": len(skills), "per_skill": per_skill,
                   "issue_counts": dict(sorted(issue_counts.items()))},
        "harness_budgets": {"claude-code": claude_listing(skills, cl), "codex": codex_listing(skills, cx)},
        "mcp": {"servers": len(per_server), "tools": len(catalog.tools), "definition_tokens_est": tool_tok,
                "share_of_claude_window_pct": round(100 * tool_tok / cl["context_window_tokens"], 2),
                "share_of_codex_window_pct": round(100 * tool_tok / cx["context_window_tokens"], 2),
                "per_server": per_server, "config_servers_without_definitions": no_defs,
                "note": ("Claude Code 2.1.328 deferred MCP definitions behind ToolSearch in the study; Codex appeared to load "
                         "them in full (unverified). The estimate is the size of the full definitions.")},
        "duplicates": {"skill_names": catalog.duplicate_skills,
                       "builtin_name_clashes": sorted(s.name for s in skills if s.name in CLAUDE_CODE_BUILTIN_SKILLS),
                       "tool_ids": sorted(set(catalog.duplicate_tools)),
                       "claude_tool_name_collisions": sorted(n for n, c in claude_names.items() if c > 1)},
        "lookalikes": pairs,
    }


def format_audit(a: dict) -> str:
    L = []
    sk = a["skills"]; cb = a["harness_budgets"]["claude-code"]; cx = a["harness_budgets"]["codex"]; m = a["mcp"]
    L.append("Skills: %d unique (%d SKILL.md files)" % (sk["unique_skills"], sk["skill_files"]))
    L.append("Claude Code listing: %s chars (≈%s tokens) vs about %s chars of room (measured on Claude Code 2.1.328) -> %s"
             % (f'{cb["listing_chars"]:,}', f'{cb["listing_tokens_est"]:,}', f'{cb["budget_chars"]:,}',
                "fits" if cb["fits"] else "OVER BUDGET"))
    if not cb["fits"]:
        L.append("  between %d and %d descriptions would be dropped (which ones depends on usage); names alone fit: %s"
                 % (cb["descriptions_dropped_min"], cb["descriptions_dropped_max"], cb["names_alone_fit"]))
    if cb["descriptions_truncated_by_cap"]:
        L.append("  %d descriptions exceed the 1,536-char cap and are cut" % cb["descriptions_truncated_by_cap"])
    L.append("Codex listing: ≈%s tokens vs budget %s tokens -> %s" % (f'{cx["listing_tokens_est"]:,}', f'{cx["budget_tokens"]:,}',
                                                                  "fits" if cx["fits"] else "OVER BUDGET"))
    if not cx["fits"] and "avg_description_chars_if_shortened_evenly" in cx:
        L.append("  descriptions would average ≈%d chars if shortened evenly" % cx["avg_description_chars_if_shortened_evenly"])
    L.append("MCP: %d servers, %d tools, ≈%s tokens of definitions if sent in full (harnesses may load them on demand instead)"
             % (m["servers"], m["tools"], f'{m["definition_tokens_est"]:,}'))
    if m["config_servers_without_definitions"]:
        L.append("  no definitions for configured servers: %s (supply --mcp-tools or run `fittingroom mcp-snapshot`)"
                 % ", ".join(m["config_servers_without_definitions"]))
    d = a["duplicates"]
    if d["skill_names"]:
        L.append("Duplicate skill names: %s" % ", ".join(sorted(d["skill_names"])))
    if d["builtin_name_clashes"]:
        L.append("Names that clash with Claude Code built-ins: %s" % ", ".join(d["builtin_name_clashes"]))
    if d["tool_ids"] or d["claude_tool_name_collisions"]:
        L.append("Duplicate tool ids: %s; Claude name collisions: %s" % (d["tool_ids"], d["claude_tool_name_collisions"]))
    if sk["issue_counts"]:
        L.append("Issues: " + ", ".join("%s %d" % kv for kv in sk["issue_counts"].items()))
    no_when = [r["name"] for r in sk["per_skill"] if any(i.startswith("no-when-to-use") for i in r["issues"])]
    if no_when:
        L.append("  never say when to use: %s%s" % (", ".join(no_when[:15]), " …" if len(no_when) > 15 else ""))
    if a["lookalikes"]:
        L.append("Look-alike pairs (description overlap): %d" % len(a["lookalikes"]))
        for p in a["lookalikes"][:10]:
            L.append("  %.2f  %s  ~  %s   [%s]" % (p["jaccard"], p["a"], p["b"], " ".join(p["shared_words"][:6])))
    L.append("These are estimates. `fittingroom listing` shows what the harness really sends, also for free.")
    return "\n".join(L)
