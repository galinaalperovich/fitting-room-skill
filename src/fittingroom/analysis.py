"""Turn runs.jsonl into tables. Deterministic: same files and seed, same numbers.

Which runs count (one rule for every number in the report):
  * the planned runs only: repetitions 0 .. reps-1 of each request. Extra runs that `--confirm-flips`
    adds for requests whose first result changed are chosen by outcome, so mixing them in would pull
    the result toward no change; they are reported separately as a stability check.
  * the paired cohort: a comparison between two setups uses only requests with a kept run in both,
    and the rates shown next to a change are computed on that same cohort, so they subtract to it.
  * skills set to run only when called by name (disable-model-invocation, Codex
    allow_implicit_invocation: false) are left out of the rates and listed as not tested.

Statistics (identical to closet-full-of-skills/analysis/analyze.py where they overlap, so imported study
data reproduces the published intervals):
  * unit of resampling = the request (a cluster); repetitions are averaged within request x condition,
    and every request weighs the same
  * 95% interval = 2.5th/97.5th percentiles (linear interpolation) of B=2,000 bootstrap resamples of
    requests, random.Random(seed) re-created for every interval, seed 20261120 by default
  * paired difference alone -> X uses the same requests in both conditions in every resample
  * when every run agrees (0% or 100%) the bootstrap is degenerate, so a Wilson score interval on the
    number of requests (not runs: repeating a request adds no new requests) is used
  * a paired change where every request moved by the same amount has no interval ("not estimable")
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
    """Share of requests (each request = the mean of its runs) with `metric` true, and a 95% interval."""
    n = len(rows)
    k = sum(1 for r in rows if r[metric])
    m = req_means(rows, metric, order)
    keys = sorted(m)
    res = {"k": k, "n": n, "n_requests": len(keys), "rate": (sum(m.values()) / len(keys)) if keys else float("nan"),
           "equal_runs_per_request": len(set(Counter(r["request_id"] for r in rows).values())) <= 1}
    lo_w, hi_w = wilson(round(res["rate"] * len(keys)), len(keys)) if keys else (float("nan"), float("nan"))
    res.update(wilson_lo=lo_w, wilson_hi=hi_w)
    if not keys:
        res.update(ci_lo=float("nan"), ci_hi=float("nan"), ci_method="no runs")
    elif k in (0, n):
        res.update(ci_lo=lo_w, ci_hi=hi_w, ci_method="Wilson score on %d requests (every run agreed)" % len(keys))
    else:
        f = lambda s: sum(m[x] for x in s) / len(s)
        lo, hi = boot(f, keys, seed, b)
        res.update(ci_lo=lo, ci_hi=hi, ci_method="request-cluster bootstrap (B=%d, seed=%d)" % (b, seed))
    return res


def paired(rows_a: List[dict], rows_b: List[dict], metric: str, order: Dict[str, tuple], seed: int = SEED, b: int = B) -> dict:
    """Change from setup a to setup b on the requests that have runs in both. rate_from/rate_to are on that
    same cohort, so rate_to - rate_from == diff."""
    ma, mb = req_means(rows_a, metric, order), req_means(rows_b, metric, order)
    keys = sorted(set(ma) & set(mb))
    if not keys:
        return {"n_pairs": 0}
    diffs = {k: mb[k] - ma[k] for k in keys}
    f = lambda s: sum(diffs[x] for x in s) / len(s)
    d = f(keys)
    res = {"diff": d, "n_pairs": len(keys), "rate_from": sum(ma[k] for k in keys) / len(keys),
           "rate_to": sum(mb[k] for k in keys) / len(keys), "requests_worse": sum(1 for k in keys if diffs[k] < 0),
           "requests_better": sum(1 for k in keys if diffs[k] > 0), "requests_same": sum(1 for k in keys if diffs[k] == 0)}
    if len(set(diffs.values())) == 1:
        res.update(ci_lo=None, ci_hi=None, ci_method="not estimable: every request changed by the same amount")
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
            "accept": r.get("accept") or [],
            "exact": bool(r.get("target") and r["target"] in (sc.get("components") or [])),
            "target_not_exposed": bool(r.get("target") and r.get("target", "").startswith("skill:") and
                                       r["target"][6:] in ((r.get("exposure") or {}).get("installed_missing") or []))}


def expected_jobs(plan: dict, run_dir: str) -> set:
    """(config, condition, request id, rep) for every planned run (extra runs not included)."""
    doc = _load_json(os.path.join(run_dir, "requests.frozen.json")) or {}
    skipped = {x.get("request_id") for x in plan.get("skipped_requests") or []}
    reps = int(plan.get("reps") or 1)
    out = set()
    for cfg in (plan.get("configs") or {}):
        for c in plan.get("conditions") or []:
            for r in doc.get("requests", []):
                if r["id"] in skipped or (c == "alone" and not r.get("target")):
                    continue
                for rep in range(reps):
                    out.add((cfg, c, r["id"], rep))
    return out


def summarize(run_dir: str, seed: int = SEED, b: int = B, at_risk_rate: float = 0.5, at_risk_drop: float = 0.3) -> dict:
    attempts = load_attempts(run_dir)
    retained, only_failed = retain(attempts)
    order = request_order(run_dir)
    plan = _load_json(os.path.join(run_dir, "plan.json")) or {}
    audit = _load_json(os.path.join(run_dir, "audit.json"))
    reps = int(plan.get("reps") or 1)
    explicit = explicit_only_targets(run_dir)
    rows = [flat(r) for r in retained]
    for r in rows:
        r["extra"] = r["rep"] >= reps
        r["explicit_only_target"] = r.get("target") in explicit
    configs = sorted({r["config"] for r in rows})
    conds = sort_conditions(set(plan.get("conditions") or []) | {r["condition"] for r in rows})
    sizes = plan.get("condition_sizes") or {}
    natural_all = [r for r in rows if r["kind"] in NATURAL and not r["explicit_only_target"]]
    nat_planned = [r for r in natural_all if not r["extra"]]
    sel = lambda rs, **kw: [r for r in rs if all(r[k] == v for k, v in kw.items())]

    # the paired cohort: requests with a kept planned run in every setup that was tested (none excluded)
    compared = [c for c in conds if c != "none"]
    cohort = {}
    for cfg in configs:
        sets = [{r["request_id"] for r in sel(nat_planned, config=cfg, condition=c)} for c in compared]
        cohort[cfg] = set.intersection(*sets) if sets and len(compared) > 1 else (sets[0] if sets else set())
    nat = [r for r in nat_planned if r["request_id"] in cohort.get(r["config"], set())]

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
                                  via_alternative=sum(1 for r in rs if r["selected"] and not r["exact"]),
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
                        paired_rows.append(dict(config=cfg, requests=kind, from_condition=x, to_condition=y, **p))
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
    controls = control_tables([r for r in rows if not r["extra"]], configs, conds, order, seed, b)
    cost = cost_tables(retained, attempts, configs, conds, run_dir)
    status = run_status(plan, run_dir, rows, only_failed, cohort, natural_all, configs, compared)
    return {"label": LABEL, "run_dir": os.path.basename(os.path.abspath(run_dir)), "plan": plan, "seed": seed, "bootstrap_resamples": b,
            "counts": {"attempts": len(attempts), "retained": len(retained), "jobs_without_valid_attempt": len(only_failed),
                       "natural_requests_runs": len(nat), "configs": configs, "conditions": conds},
            "status": status, "stability": stability(natural_all, configs, compared, order),
            "explicit_only": sorted(explicit),
            "rates": rates, "rates_first_batch": rates_first, "paired": paired_rows, "misses": misses,
            "termination": term_rows, "lexical_overlap": overlap_rows, "per_target": per_target, "at_risk": at_risk,
            "controls": controls, "cost": cost, "runs": rows, "audit": audit,
            "request_texts": request_texts(run_dir), "descriptions": descriptions(run_dir),
            "listing": (_load_json(os.path.join(run_dir, "listing.json")) or {}).get("rows", [])}


def explicit_only_targets(run_dir: str) -> set:
    doc = _load_json(os.path.join(run_dir, "catalog.json")) or {}
    out = set()
    for s_ in doc.get("skills", []):
        pol = s_.get("policy") or {}
        if pol.get("disable-model-invocation") is True or pol.get("allow_implicit_invocation") is False:
            out.add("skill:" + s_["name"])
    return out


def run_status(plan, run_dir, rows, only_failed, cohort, natural_all, configs, compared) -> dict:
    """Is the comparison complete? Planned runs done, requests in the paired cohort, what is missing."""
    expected = expected_jobs(plan, run_dir)
    done = {(r["config"], r["condition"], r["request_id"], r["rep"]) for r in rows if not r["extra"]}
    missing = expected - done if expected else set()
    nat_ids = {r["request_id"] for r in natural_all}
    out = {"planned_runs": len(expected) if expected else None, "planned_done": len(expected & done) if expected else len(done),
           "planned_missing": len(missing), "failed_jobs": len(only_failed),
           "missing_by_condition": dict(Counter(m[1] for m in missing)),
           "extra_runs": sum(1 for r in rows if r["extra"]),
           "conditions_compared": compared,
           "paired_requests": {cfg: len(cohort.get(cfg, set())) for cfg in configs},
           "natural_requests": len(nat_ids)}
    out["outside_cohort"] = {cfg: len({r["request_id"] for r in natural_all if r["config"] == cfg}) - len(cohort.get(cfg, set())) for cfg in configs}
    if not rows:
        out["state"] = "empty"
    elif len(compared) > 1 and not any(out["paired_requests"].values()):
        out["state"] = "no comparison"
    elif missing or only_failed:
        out["state"] = "partial"
    else:
        out["state"] = "complete"
    return out


def stability(natural_all, configs, compared, order) -> dict:
    """What the extra runs showed for requests whose first result changed between alone and a larger setup.
    held: the extra runs moved the same way; reversed: the other way; none: no difference in the extra runs."""
    out = {"requests": 0, "held": 0, "reversed": 0, "none": 0, "extra_runs": 0, "rows": []}
    if "alone" not in compared:
        return out
    for cfg in configs:
        for c in [x for x in compared if x != "alone"]:
            first, extra = {}, defaultdict(lambda: {"alone": [], c: []})
            for r in natural_all:
                if r["config"] != cfg or r["condition"] not in ("alone", c):
                    continue
                if r["rep"] == 0:
                    first[(r["request_id"], r["condition"])] = 1.0 if r["selected"] else 0.0
                elif r["extra"]:
                    extra[r["request_id"]][r["condition"]].append(1.0 if r["selected"] else 0.0)
            for rid, e in sorted(extra.items(), key=lambda kv: order.get(kv[0], ("", 0, kv[0]))):
                if not e["alone"] or not e[c] or (rid, "alone") not in first or (rid, c) not in first:
                    continue
                d0 = first[(rid, c)] - first[(rid, "alone")]
                d1 = sum(e[c]) / len(e[c]) - sum(e["alone"]) / len(e["alone"])
                verdict = "none" if d1 == 0 else ("held" if (d1 > 0) == (d0 > 0) else "reversed")
                out["requests"] += 1; out[verdict] += 1; out["extra_runs"] += len(e["alone"]) + len(e[c])
                out["rows"].append({"config": cfg, "condition": c, "request_id": rid, "first_change": d0, "extra_change": d1, "verdict": verdict})
    return out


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
    """One row per skill or tool, from the same planned runs and paired cohort as the headline.
    rate_<condition> is the share of its requests picked (request-weighted, like every rate); "<condition>"
    keeps the run count "k/n" as supporting evidence. change = rate_<largest> - rate_alone on the same requests."""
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
            pick = lambda c: [r for r in nat if r["config"] == cfg and r["target"] == t and r["condition"] == c]
            rates_ = {}
            for c in conds:
                rs = pick(c)
                if rs:
                    k = sum(r["selected"] for r in rs)
                    rr = req_means(rs, "selected", order)
                    rates_[c] = sum(rr.values()) / len(rr)
                    row[c] = "%d/%d" % (k, len(rs))
                    row["rate_" + c] = rates_[c]
                    row["requests_" + c] = len(rr)
                    row["via_alternative_" + c] = sum(1 for r in rs if r["selected"] and not r["exact"])
            if "alone" in rates_ and largest in rates_ and largest != "alone":
                p = paired(pick("alone"), pick(largest), "selected", order, seed, b)
                if p.get("n_pairs"):
                    row.update(change=p["diff"], change_lo=p["ci_lo"], change_hi=p["ci_hi"], change_pairs=p["n_pairs"],
                               change_method=p["ci_method"], requests_worse=p["requests_worse"], requests_better=p["requests_better"])
            out.append(row)
            if "change" in row:
                drop = -row["change"]
                if rates_[largest] < thr_rate or drop >= thr_drop:
                    misses = [r for r in pick(largest) if not r["selected"]]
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
