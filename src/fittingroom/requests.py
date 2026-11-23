"""Request sets: load user-written requests (preferred) or generate them, then freeze with a hash.

A frozen request file is what every run points to. The runner refuses an unfrozen or edited file,
and every run record and report carries its sha256, so results can be tied to the exact requests.

Request kinds:
  skill / tool   natural request written for one target component (scored against `accept`)
  explicit       positive control: the request names the component ("use the pdf skill to ...")
  negative       control that no installed component should serve; correct = nothing selected
"""
from __future__ import annotations

import csv
import datetime as _dt
import json
import os
import re
import subprocess
import tempfile
from typing import Dict, List, Optional

from .catalog import Catalog, canonical_json, normalize_component, sha256_text, split_component

SCHEMA = "fittingroom.requests/1"
KINDS = {"skill", "tool", "explicit", "negative"}


# --------------------------------------------------------------------------- lexical overlap
def name_words(cid: str) -> List[str]:
    """Words of a component's name that a request could share: 'skill:seo-audit' -> ['seo', 'audit']."""
    kind, name = split_component(cid)
    if kind == "tool":
        server, _, tool = name.partition(".")
        parts = re.split(r"[^a-z0-9]+", (server + " " + tool).lower())
    else:
        parts = re.split(r"[^a-z0-9]+", name.lower())
    return sorted({p for p in parts if len(p) >= 3})


def _stem(w: str) -> str:
    for suf in ("ing", "es", "s", "ed"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def lexical_overlap(text: str, cid: str) -> List[str]:
    """Name words of the target that also occur in the request (light stemming, case-insensitive)."""
    req = {_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower())}
    return [w for w in name_words(cid) if _stem(w) in req]


# --------------------------------------------------------------------------- loading user files
def _rows_from_file(path: str) -> List[dict]:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".csv":
        return list(csv.DictReader(open(path, encoding="utf-8", newline="")))
    text = open(path, encoding="utf-8").read()
    if ext in (".yaml", ".yml"):
        import yaml
        data = yaml.safe_load(text)
    else:
        data = json.loads(text)
    if isinstance(data, dict) and data.get("schema") == SCHEMA:
        return data["requests"]
    if isinstance(data, dict) and "requests" in data and isinstance(data["requests"], list):
        data = data["requests"]
    if isinstance(data, dict):  # {target: [texts]}, the study's prompts.json shape ('repo:name' keys allowed)
        rows = []
        for key, texts in data.items():
            target = key.split(":")[-1] if not key.startswith(("skill:", "tool:")) else key
            for t in texts:
                rows.append({"target": target, "text": t})
        return rows
    if isinstance(data, list):
        return data
    raise ValueError("unrecognised request file: %s" % path)


def normalize_rows(rows: List[dict], origin: str = "user") -> List[dict]:
    out, counters = [], {}
    for r in rows:
        text = (r.get("text") or r.get("request") or r.get("prompt") or "").strip()
        if not text:
            continue
        kind = (r.get("kind") or "").strip().lower()
        target_raw = (r.get("target") or "").strip()
        if not target_raw or kind == "negative":
            kind, target = "negative", None
        else:
            target = normalize_component(target_raw)
            if not kind:
                kind = split_component(target)[0]
        if kind not in KINDS:
            raise ValueError("unknown request kind %r" % kind)
        accept = r.get("accept") or ([target] if target else [])
        if isinstance(accept, str):
            accept = [a for a in re.split(r"[;|]", accept) if a.strip()]
        accept = sorted({normalize_component(a) for a in accept})
        if target and target not in accept:
            accept = sorted(set(accept) | {target})
        base = (target or "negative")
        idx = counters.get(base, 0); counters[base] = idx + 1
        rid = str(r.get("id") or "%s#%d" % (base, idx))
        out.append({"id": rid, "kind": kind, "target": target, "index": idx, "text": text, "accept": accept,
                    "origin": r.get("origin") or origin,
                    "lexical_overlap": lexical_overlap(text, target) if target and kind != "explicit" else []})
    ids = [r["id"] for r in out]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        raise ValueError("duplicate request ids: %s" % dup)
    return out


# --------------------------------------------------------------------------- freezing
def requests_hash(requests: List[dict]) -> str:
    return sha256_text(canonical_json(requests))


def freeze(requests: List[dict], source: str, catalog: Optional[Catalog] = None, note: str = "") -> dict:
    doc = {"schema": SCHEMA, "frozen_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
           "source": source, "note": note, "n_requests": len(requests), "requests": requests,
           "sha256": requests_hash(requests)}
    if catalog is not None:
        missing = sorted({a for r in requests for a in r["accept"] if catalog.get(a) is None})
        doc["targets_not_in_catalog"] = missing
    return doc


def load_frozen(path: str) -> dict:
    doc = json.load(open(path, encoding="utf-8"))
    if doc.get("schema") != SCHEMA or "sha256" not in doc:
        raise ValueError("%s is not a frozen request file; run `fittingroom requests freeze` first" % path)
    h = requests_hash(doc["requests"])
    if h != doc["sha256"]:
        raise ValueError("%s was edited after freezing (sha256 %s != recorded %s); re-freeze it" % (path, h[:12], doc["sha256"][:12]))
    return doc


# --------------------------------------------------------------------------- generation
QUOTED = re.compile(r"[\"“']([^\"”']{12,140})[\"”']")
_END = r"(?=[.;:](?:\s|$)|$)"   # a clause ends at . ; : followed by a space or the end (so 'CHANGELOG.md' survives)
CLAUSES = [
    (re.compile(r"\b(?:the )?user (?:wants|asks|needs) to ([^;:]{8,140}?)" + _END, re.I), "I want to {}."),
    (re.compile(r"\b(?:asked|wants?|needs?) to ([^;:]{8,140}?)" + _END, re.I), "Can you {}?"),
    (re.compile(r"\buse (?:this |it )?(?:skill )?(?:when|for|to) ([^;:]{8,140}?)" + _END, re.I), "Help me with this: {}."),
    (re.compile(r"\bwhen (?:you need to|you want to) ([^;:]{8,140}?)" + _END, re.I), "I need to {}."),
]
_SUBJECT = re.compile(r"\b(?:the user|a user|someone|the developer)\s+(\w+)\b", re.I)


def _base_verb(w: str) -> str:
    lw = w.lower()
    if lw.endswith(("shes", "ches", "xes", "sses", "zes")):
        return w[:-2]
    if lw.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if lw.endswith("s") and not lw.endswith("ss"):
        return w[:-1]
    return w


def _first_person(clause: str) -> str:
    """'the user shares a plan' -> 'I share a plan' (rough; drafts are meant to be reviewed)."""
    clause = _SUBJECT.sub(lambda m: "I " + _base_verb(m.group(1)), clause)
    return re.sub(r"\b(the user|users)\b", "I", clause, flags=re.I)


def template_candidates(text: str) -> List[str]:
    """Deterministic request candidates from a description: quoted example phrases, then
    rewritten trigger clauses. Plain text processing; no model involved."""
    out = []
    for q in QUOTED.findall(text):
        q = q.strip()
        if len(q.split()) >= 3:
            out.append(q[0].upper() + q[1:])
    for rx, fmt in CLAUSES:
        for m in rx.finditer(text):
            clause = _first_person(m.group(1).strip().rstrip(","))
            out.append(fmt.format(clause))
    seen, uniq = set(), []
    for c in out:
        k = c.lower()
        if k not in seen:
            seen.add(k); uniq.append(c)
    return uniq


def generate_template(catalog: Catalog, per_target: int = 3, include_tools: bool = True) -> Dict[str, list]:
    """Returns {"kept": rows, "removed": rows-with-reason}. Requests that share a word with the
    target's name are removed: they would test word matching, not routing."""
    kept, removed = [], []
    comps = [(s.id, s.listing_text) for s in catalog.skills]
    if include_tools:
        comps += [(t.id, t.description) for t in catalog.tools]
    for cid, text in comps:
        n = 0
        for cand in template_candidates(text):
            ov = lexical_overlap(cand, cid)
            if ov:
                removed.append({"target": cid, "text": cand, "reason": "shares name words: " + ",".join(ov)})
                continue
            if n < per_target:
                kept.append({"target": cid, "text": cand, "origin": "generated:template"}); n += 1
    return {"kept": kept, "removed": removed}


GEN_PROMPT = """You write test requests for a tool-selection benchmark.
Component: {cid}
Description: {desc}

Write {n} different, realistic requests a user might type when they need this component.
Rules: do not name the component, do not use any of these words: {banned}; no slash commands;
do not mention skills, tools or plugins. Each request is one or two sentences.
Reply with only a JSON array of strings."""


def generate_with_claude(catalog: Catalog, per_target: int = 3, model: str = "haiku", claude_bin: str = "claude",
                         runner=subprocess.run, timeout: int = 180) -> Dict[str, list]:
    """Ask Claude Code (headless, isolated, no tools needed) to write requests; then apply the same
    name-word filter. Counts as model calls on your Claude account. `runner` is injectable for tests."""
    kept, removed, errors = [], [], []
    for comp in list(catalog.skills) + list(catalog.tools):
        cid = comp.id
        desc = comp.listing_text if hasattr(comp, "listing_text") else comp.description
        prompt = GEN_PROMPT.format(cid=cid, desc=desc[:1500], n=per_target + 2, banned=", ".join(name_words(cid)) or "(none)")
        with tempfile.TemporaryDirectory(prefix="fittingroom-gen-") as tmp:
            cmd = [claude_bin, "-p", prompt, "--output-format", "json", "--model", model, "--max-turns", "1",
                   "--setting-sources", "project", "--strict-mcp-config", "--no-session-persistence"]
            try:
                pr = runner(cmd, cwd=tmp, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
                res = json.loads(pr.stdout).get("result", "")
                m = re.search(r"\[.*\]", res, re.S)
                texts = json.loads(m.group(0)) if m else []
            except Exception as ex:
                errors.append({"target": cid, "error": repr(ex)[:200]}); continue
        n = 0
        for t in texts:
            if not isinstance(t, str) or not t.strip():
                continue
            ov = lexical_overlap(t, cid)
            if ov:
                removed.append({"target": cid, "text": t, "reason": "shares name words: " + ",".join(ov)}); continue
            if n < per_target:
                kept.append({"target": cid, "text": t.strip(), "origin": "generated:claude:" + model}); n += 1
    return {"kept": kept, "removed": removed, "errors": errors}
