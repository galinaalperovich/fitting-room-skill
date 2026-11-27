"""Turn runs.jsonl into tables. Deterministic: same files and seed, same numbers.

Statistics (identical to closet-full-of-skills/analysis/analyze.py, so imported study data
reproduces the published intervals exactly):
  * unit of resampling = the request (a cluster); repetitions are averaged within request x condition
  * 95% interval = 2.5th/97.5th percentiles (linear interpolation) of B=2,000 bootstrap resamples of
    requests, random.Random(seed) re-created for every interval, seed 20261120 by default
  * paired difference alone -> X uses the same requests in both conditions in every resample
  * when every run agrees (0% or 100%) the bootstrap is degenerate, so the Wilson score interval is used
Everything is "selection within the observation window", never answer quality.
"""
from __future__ import annotations

import json
import math
import os
import random
from collections import Counter, defaultdict
from typing import Callable, Dict, List, Optional, Tuple

from .runner import condition_rank, sort_conditions
from .score import MISS_CLASSES

SEED = 20261120
B = 2000
LABEL = "Selection within the observation window, not answer quality."
NATURAL = ("skill", "tool")


# --------------------------------------------------------------------------- loading
def load_attempts(run_dir: str) -> List[dict]:
    out = []
    with open(os.path.join(run_dir, "runs.jsonl"), encoding="utf-8") as fh:
        for ln, line in enumerate(fh, 1):
            if line.strip():
                r = json.loads(line)
                r["_line"] = ln
                out.append(r)
    return out


def retain(attempts: List[dict]) -> Tuple[List[dict], List[dict]]:
    """First attempt per job without an infrastructure failure (file order). Never chosen by outcome.
    Returns (retained, jobs that only ever failed)."""
    first_ok, failed = {}, {}
    for r in attempts:
        key = (r["config"], r["condition"], r["request_id"], r["rep"])
        if r["infra_fail"]:
            failed.setdefault(key, r)
        elif key not in first_ok:
            first_ok[key] = r
    only_failed = [r for k, r in failed.items() if k not in first_ok]
    return list(first_ok.values()), only_failed


def request_order(run_dir: str) -> Dict[str, tuple]:
    """Sort key per request id: (target, index, id), the study's (target, i) order."""
    p = os.path.join(run_dir, "requests.frozen.json")
    if not os.path.exists(p):
        return {}
    doc = json.load(open(p, encoding="utf-8"))
    return {r["id"]: (r.get("target") or "", r.get("index", 0), r["id"]) for r in doc["requests"]}


# --------------------------------------------------------------------------- statistics
def wilson(k: int, n: int, z: float = 1.96) -> Tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - h) / d, (c + h) / d)


def pct(xs: List[float], q: float) -> float:
    xs = sorted(xs)
    i = (len(xs) - 1) * q
    lo, hi = int(math.floor(i)), int(math.ceil(i))
    return xs[lo] + (xs[hi] - xs[lo]) * (i - lo)


def boot(fn: Callable[[list], float], keys: list, seed: int = SEED, b: int = B) -> Tuple[float, float]:
    rnd = random.Random(seed)
    out = []
    for _ in range(b):
        s = [rnd.choice(keys) for _ in keys]
        out.append(fn(s))
    return pct(out, .025), pct(out, .975)


def req_means(rows: List[dict], metric: str, order: Dict[str, tuple]) -> Dict[tuple, float]:
    m = defaultdict(list)
    for r in rows:
        m[order.get(r["request_id"], ("", 0, r["request_id"]))].append(1.0 if r[metric] else 0.0)
    return {k: sum(v) / len(v) for k, v in m.items()}


def rate(rows: List[dict], metric: str, order: Dict[str, tuple], seed: int = SEED, b: int = B) -> dict:
    n = len(rows)
    k = sum(1 for r in rows if r[metric])
    lo_w, hi_w = wilson(k, n)
    res = {"k": k, "n": n, "rate": k / n if n else float("nan"), "wilson_lo": lo_w, "wilson_hi": hi_w}
    m = req_means(rows, metric, order)
    keys = sorted(m)
    res["n_requests"] = len(keys)
    if keys:
        # Every request weighs the same, however many runs it had (extra runs for changed requests must not
        # count three times). With the same number of runs per request this equals k / n.
        res["rate"] = sum(m.values()) / len(keys)
        res["equal_runs_per_request"] = len(set(Counter(r["request_id"] for r in rows).values())) == 1
    if n == 0:
        res.update(ci_lo=float("nan"), ci_hi=float("nan"), ci_method="no runs")
    elif k in (0, n):
        res.update(ci_lo=lo_w, ci_hi=hi_w, ci_method="Wilson score (all runs agree)")
    else:
        f = lambda s: sum(m[x] for x in s) / len(s)
        lo, hi = boot(f, keys, seed, b)
        res.update(ci_lo=lo, ci_hi=hi, ci_method="request-cluster bootstrap (B=%d, seed=%d)" % (b, seed))
    return res


def paired(rows_a: List[dict], rows_b: List[dict], metric: str, order: Dict[str, tuple], seed: int = SEED, b: int = B) -> dict:
    ma, mb = req_means(rows_a, metric, order), req_means(rows_b, metric, order)
    keys = sorted(set(ma) & set(mb))
    if not keys:
        return {"n_pairs": 0}
    diffs = {k: mb[k] - ma[k] for k in keys}
    f = lambda s: sum(diffs[x] for x in s) / len(s)
    d = f(keys)
    res = {"diff": d, "n_pairs": len(keys), "requests_worse": sum(1 for k in keys if diffs[k] < 0),
           "requests_better": sum(1 for k in keys if diffs[k] > 0), "requests_same": sum(1 for k in keys if diffs[k] == 0)}
    if len(set(diffs.values())) == 1:
        res.update(ci_lo=d, ci_hi=d, ci_method="none: every request changed by the same amount")
    else:
        lo, hi = boot(f, keys, seed, b)
        res.update(ci_lo=lo, ci_hi=hi, ci_method="paired request-cluster bootstrap (B=%d, seed=%d)" % (b, seed))
    return res


# --------------------------------------------------------------------------- tables
def flat(r: dict) -> dict:
    sc = r["score"]
    return {"attempt_id": r["attempt_id"], "config": r["config"], "condition": r["condition"], "request_id": r["request_id"],
            "rep": r["rep"], "kind": r["kind"], "target": r.get("target"), "selected": bool(sc.get("selected")),
            "first_batch_target": bool(sc.get("first_batch_target")), "miss_class": sc.get("miss_class"),
            "correct_negative": sc.get("correct_negative"), "termination": r["termination"],
            "components": sc.get("components") or [], "builtins": sc.get("builtins") or [],
            "evidence_lines": sc.get("evidence_lines") or [], "raw_log": r.get("raw_log"),
            "lexical_overlap": bool(r.get("lexical_overlap")), "cost_usd": r.get("cost_usd"),
            "n_installed": (r.get("n_installed") or {}).get("skills", 0) + (r.get("n_installed") or {}).get("tools", 0),
            "target_not_exposed": bool(r.get("target") and r.get("target", "").startswith("skill:") and
                                       r["target"][6:] in ((r.get("exposure") or {}).get("installed_missing") or []))}


def summarize(run_dir: str, seed: int = SEED, b: int = B, at_risk_rate: float = 0.5, at_risk_drop: float = 0.3) -> dict:
    attempts = load_attempts(run_dir)
    retained, only_failed = retain(attempts)
    order = request_order(run_dir)
    plan = _load_json(os.path.join(run_dir, "plan.json")) or {}
    audit = _load_json(os.path.join(run_dir, "audit.json"))
    rows = [flat(r) for r in retained]
    configs = sorted({r["config"] for r in rows})
    conds = sort_conditions({r["condition"] for r in rows})
    sizes = plan.get("condition_sizes") or {}
    nat = [r for r in rows if r["kind"] in NATURAL]
    sel = lambda rs, **kw: [r for r in rs if all(r[k] == v for k, v in kw.items())]

    rates, rates_first, paired_rows, misses, term_rows, overlap_rows = [], [], [], [], [], []
    kinds_present = sorted({r["kind"] for r in nat})
    for cfg in configs:
        for kind in (["all"] + kinds_present if len(kinds_present) > 1 else ["all"]):
            base = sel(nat, config=cfg) if kind == "all" else sel(nat, config=cfg, kind=kind)
            for c in conds:
                rs = sel(base, condition=c)
                if not rs:
                    continue
                a = rate(rs, "selected", order, seed, b)
                f = rate(rs, "first_batch_target", order, seed, b)
                tl = [r for r in rs if r["termination"] == "turn_limit"]
                rates.append(dict(config=cfg, requests=kind, condition=c, installed=sizes.get(c), **a,
                                  first_batch_k=f["k"], first_batch_rate=f["rate"],
                                  turn_limited=len(tl), turn_limited_with_target=sum(1 for r in tl if r["selected"]),
                                  target_not_exposed=sum(1 for r in rs if r["target_not_exposed"])))
                if kind == "all":
                    rates_first.append(dict(config=cfg, condition=c, **f))
                    mc = Counter(r["miss_class"] for r in rs if not r["selected"])
                    misses.append(dict(config=cfg, condition=c, n=len(rs), selected=a["k"], **{m: mc.get(m, 0) for m in MISS_CLASSES}))
                    for ov in (True, False):
                        sub = [r for r in rs if r["lexical_overlap"] == ov]
                        if sub:
                            o = rate(sub, "selected", order, seed, b)
                            overlap_rows.append(dict(config=cfg, condition=c, request_shares_name_word=ov, k=o["k"], n=o["n"], rate=o["rate"]))
            if kind == "all":
                pairs = []
                if "alone" in conds:
                    pairs += [("alone", c) for c in conds if condition_rank(c) > condition_rank("alone")]
                ordered = [c for c in conds if c not in ("none",)]
                pairs += [(x, y) for x, y in zip(ordered, ordered[1:]) if (x, y) not in pairs]
                for x, y in pairs:
                    ra, rb = sel(base, condition=x), sel(base, condition=y)
                    if ra and rb:
                        p = paired(ra, rb, "selected", order, seed, b)
                        if p.get("n_pairs"):
                            paired_rows.append(dict(config=cfg, from_condition=x, to_condition=y, **p))
    for cfg in configs:
        for c in conds:
            ats = [a for a in attempts if a["config"] == cfg and a["condition"] == c]
            ret = sel(rows, config=cfg, condition=c)
            if not ats:
                continue
            tc = Counter(a["termination"] for a in ats)
            term_rows.append(dict(config=cfg, condition=c, attempts=len(ats), retained=len(ret),
                                  infra_failed_attempts=sum(1 for a in ats if a["infra_fail"]),
                                  jobs_without_valid_attempt=sum(1 for a in only_failed if a["config"] == cfg and a["condition"] == c),
                                  completed=sum(1 for r in ret if r["termination"] == "completed"),
                                  turn_limit=sum(1 for r in ret if r["termination"] == "turn_limit"),
                                  by_termination=dict(sorted(tc.items()))))

    per_target, at_risk = per_target_tables(nat, configs, conds, order, rows, audit, at_risk_rate, at_risk_drop, seed, b)
    controls = control_tables(rows, configs, conds, order, seed, b)
    cost = cost_tables(retained, attempts, configs, conds, run_dir)
    return {"label": LABEL, "run_dir": os.path.basename(os.path.abspath(run_dir)), "plan": plan, "seed": seed, "bootstrap_resamples": b,
            "counts": {"attempts": len(attempts), "retained": len(retained), "jobs_without_valid_attempt": len(only_failed),
                       "natural_requests_runs": len(nat), "configs": configs, "conditions": conds},
            "rates": rates, "rates_first_batch": rates_first, "paired": paired_rows, "misses": misses,
            "termination": term_rows, "lexical_overlap": overlap_rows, "per_target": per_target, "at_risk": at_risk,
            "controls": controls, "cost": cost, "runs": rows, "audit": audit,
            "request_texts": request_texts(run_dir), "descriptions": descriptions(run_dir),
            "listing": (_load_json(os.path.join(run_dir, "listing.json")) or {}).get("rows", [])}


def request_texts(run_dir: str) -> Dict[str, str]:
    """Request id -> the request as typed, from requests.frozen.json (for the report's request-by-request view)."""
    doc = _load_json(os.path.join(run_dir, "requests.frozen.json")) or {}
    return {r["id"]: r.get("text", "") for r in doc.get("requests", []) if r.get("id")}


def descriptions(run_dir: str) -> Dict[str, str]:
    """Component id -> its description as the agent saw it, from catalog.json."""
    doc = _load_json(os.path.join(run_dir, "catalog.json")) or {}
    out = {}
    for s_ in doc.get("skills", []):
        out["skill:" + s_["name"]] = " ".join(x for x in (s_.get("description", ""), s_.get("when_to_use", "")) if x)
    for t in doc.get("tools", []):
        out["tool:%s.%s" % (t["server"], t["name"])] = t.get("description", "")
    return out


def per_target_tables(nat, configs, conds, order, rows, audit, thr_rate, thr_drop, seed=SEED, b=B):
    out, risk = [], []
    largest = [c for c in conds if c != "none"][-1] if conds else None
    lookalikes = defaultdict(list)
    issues = {}
    if audit:
        for p in audit.get("lookalikes", []):
            lookalikes[p["a"]].append((p["b"], p["jaccard"])); lookalikes[p["b"]].append((p["a"], p["jaccard"]))
        for s in audit.get("skills", {}).get("per_skill", []):
            issues[s["id"]] = s["issues"]
    for cfg in configs:
        for t in sorted({r["target"] for r in nat if r["config"] == cfg}):
            row = {"config": cfg, "target": t}
            rates_ = {}
            for c in conds:
                rs = [r for r in nat if r["config"] == cfg and r["target"] == t and r["condition"] == c]
                if rs:
                    k = sum(r["selected"] for r in rs)
                    row[c] = "%d/%d" % (k, len(rs)); rates_[c] = k / len(rs)
            if "alone" in rates_ and largest in rates_ and largest != "alone":
                # paired change alone -> largest on this target's own requests (few requests, so wide intervals)
                pick = lambda c: [r for r in nat if r["config"] == cfg and r["target"] == t and r["condition"] == c]
                p = paired(pick("alone"), pick(largest), "selected", order, seed, b)
                if p.get("n_pairs"):
                    row.update(change=p["diff"], change_lo=p["ci_lo"], change_hi=p["ci_hi"], change_pairs=p["n_pairs"],
                               requests_worse=p["requests_worse"], requests_better=p["requests_better"])
            out.append(row)
            if "alone" in rates_ and largest in rates_ and largest != "alone":
                drop = rates_["alone"] - rates_[largest]
                if rates_[largest] < thr_rate or drop >= thr_drop:
                    misses = [r for r in nat if r["config"] == cfg and r["target"] == t and r["condition"] == largest and not r["selected"]]
                    instead = Counter(c for r in misses for c in r["components"] if c != t)
                    risk.append({"config": cfg, "target": t, "alone_rate": rates_["alone"], "largest_condition": largest,
                                 "largest_rate": rates_[largest], "drop": drop,
                                 "picked_instead": instead.most_common(3),
                                 "miss_classes": dict(Counter(r["miss_class"] for r in misses)),
                                 "lookalikes": sorted(lookalikes.get(t, []), key=lambda x: -x[1])[:3],
                                 "audit_issues": issues.get(t, [])})
    risk.sort(key=lambda r: (r["config"], r["largest_rate"], -r["drop"], r["target"]))
    return out, risk


def control_tables(rows, configs, conds, order, seed, b):
    out = []
    for cfg in configs:
        for c in conds:
            neg = [r for r in rows if r["config"] == cfg and r["condition"] == c and r["kind"] == "negative"]
            if neg:
                fp = Counter(x for r in neg if not r["correct_negative"] for x in r["components"])
                k = sum(1 for r in neg if r["correct_negative"])
                lo, hi = wilson(k, len(neg))
                out.append({"config": cfg, "condition": c, "control": "negative", "n": len(neg), "correct": k,
                            "rate": k / len(neg), "wilson_lo": lo, "wilson_hi": hi, "selected_anyway": fp.most_common(5)})
            ex = [r for r in rows if r["config"] == cfg and r["condition"] == c and r["kind"] == "explicit"]
            if ex:
                a = rate(ex, "selected", order, seed, b)
                out.append({"config": cfg, "condition": c, "control": "explicit", "n": a["n"], "correct": a["k"], "rate": a["rate"],
                            "wilson_lo": a["wilson_lo"], "wilson_hi": a["wilson_hi"], "selected_anyway": []})
    return out


def cost_tables(retained, attempts, configs, conds, run_dir):
    rows = []
    for cfg in configs:
        for c in conds:
            ats = [a for a in attempts if a["config"] == cfg and a["condition"] == c]
            if not ats:
                continue
            costs = [a["cost_usd"] for a in ats if a.get("cost_usd") is not None]
            rows.append({"config": cfg, "condition": c, "attempts": len(ats), "with_cost": len(costs),
                         "total_usd": round(sum(costs), 6), "mean_usd": round(sum(costs) / len(costs), 6) if costs else None,
                         "bases": sorted({a.get("cost_basis") or "not reported" for a in ats})})
    ledger_total = None
    lp = os.path.join(run_dir, "ledger.jsonl")
    if os.path.exists(lp):
        ledger_total = 0.0
        for line in open(lp, encoding="utf-8"):
            try:
                ledger_total += json.loads(line).get("cost_usd") or 0.0
            except Exception:
                pass
    return {"rows": rows, "total_usd": round(sum(r["total_usd"] for r in rows), 6),
            "ledger_total_usd": None if ledger_total is None else round(ledger_total, 6),
            "attempts_without_cost": sum(r["attempts"] - r["with_cost"] for r in rows)}


def _load_json(p: str) -> Optional[dict]:
    if os.path.exists(p):
        return json.load(open(p, encoding="utf-8"))
    return None
