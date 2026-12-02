"""Plan and execute runs: same frozen requests under each condition, raw logs, resume, spend budget.

Conditions (applied per request, so pairs share the request):
  alone   only the request's target component is installed (negative controls are skipped here)
  nN      the target plus N-1 others, taken in a fixed seeded order (nested: n20 is inside n200)
  full    the whole catalog
Order of execution is shuffled with the seed, so conditions are interleaved in time.

Retry rule (as in the study): a job's result is its first attempt without an infrastructure failure;
attempts are never chosen by outcome. Re-running the same command resumes and retries only
infrastructure failures (timeouts, rate limits, harness errors).
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import platform
import random
import re
import shutil
import sys
import tempfile
import threading
import time
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from . import __version__
from .adapters import build_index
from .adapters.base import TERMINATIONS_INFRA, finalize_termination, read_raw, run_logged
from .audit import CHARS_PER_TOKEN
from .catalog import Catalog, canonical_json, sha256_text
from .cost import Ledger, estimate_per_run, price_for, cost_from_usage
from .score import score
from .workspace import read_server_calls, read_server_connections, stub_texts, write_mcp, write_skills

RUN_SCHEMA = "fittingroom.run/1"
HOME = os.path.expanduser("~")


# --------------------------------------------------------------------------- conditions
def parse_conditions(text: str) -> List[str]:
    out = []
    for c in [x.strip().lower() for x in text.split(",") if x.strip()]:
        if c in ("alone", "full", "none"):
            out.append(c)
        elif re.match(r"^n?\d+$", c):
            out.append("n%d" % int(c.lstrip("n")))
        else:
            raise ValueError("unknown condition %r (use alone, full, none or a number such as 20)" % c)
    return sort_conditions(sorted(set(out)))


def condition_rank(c: str) -> Tuple[int, int]:
    if c == "none":
        return (0, 0)
    if c == "alone":
        return (1, 0)
    if c.startswith("n"):
        return (2, int(c[1:]))
    return (3, 0)


def sort_conditions(cs) -> List[str]:
    return sorted(cs, key=condition_rank)


def filler_order(catalog: Catalog, seed: int) -> List[str]:
    ids = sorted(catalog.ids)
    random.Random(seed).shuffle(ids)
    return ids


def components_for(condition: str, request: dict, catalog: Catalog, order: List[str]) -> Optional[List[str]]:
    target = request.get("target")
    if condition == "none":
        return []
    if condition == "alone":
        if not target:
            return None  # negatives have no 'alone'
        return [target]
    if condition == "full":
        return list(catalog.ids)
    n = int(condition[1:])
    base = [target] if target else []
    rest = [c for c in order if c != target]
    return base + rest[: max(0, n - len(base))]


# --------------------------------------------------------------------------- helpers
def slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("_")[:80]


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def scrub_home(obj):
    """Replace the home folder in paths with '~' (raw headers and plans are meant to be shareable)."""
    if isinstance(obj, str):
        return obj.replace(HOME, "~") if HOME and HOME != "/" else obj
    if isinstance(obj, list):
        return [scrub_home(x) for x in obj]
    if isinstance(obj, dict):
        return {k: scrub_home(v) for k, v in obj.items()}
    return obj


def now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- the run
class Runner:
    def __init__(self, out_dir: str, catalog: Catalog, requests_doc: dict, requests_path: str, adapters: list,
                 conditions: List[str], reps: int = 1, seed: int = 20261120, stub_style: str = "neutral",
                 parallel: int = 4, max_spend_usd: Optional[float] = 10.0, allow_paid: bool = False,
                 est_override: Optional[Tuple[float, float]] = None, stop_on_rate_limit: bool = True,
                 keep_workspaces: bool = False, limit: Optional[int] = None, prices: Optional[dict] = None,
                 audit: Optional[dict] = None, log=print, capture_listing: bool = False, confirm: int = 0):
        self.out = out_dir
        self.catalog = catalog
        self.req_doc = requests_doc
        self.req_path = requests_path
        self.requests = {r["id"]: r for r in requests_doc["requests"]}
        self.adapters = {a.config_id(): a for a in adapters}
        if len(self.adapters) != len(adapters):
            raise ValueError("two adapters share a configuration id")
        self.conditions = conditions
        self.reps = reps
        self.seed = seed
        self.stubs = stub_texts(stub_style)
        self.parallel = max(1, parallel)
        self.cap = max_spend_usd
        self.allow_paid = allow_paid
        self.est_override = est_override
        self.stop_on_rate_limit = stop_on_rate_limit
        self.keep = keep_workspaces
        self.limit = limit
        self.prices = prices
        self.audit = audit
        self.log = log
        self.capture_listing = capture_listing
        self.confirm = max(0, int(confirm))
        self.order = filler_order(catalog, seed)
        self.index = build_index(catalog)
        self.lock = threading.Lock()
        self.stop_reason: Optional[str] = None
        self.observed: Dict[Tuple[str, str], List[float]] = defaultdict(list)

    # ---- planning
    def jobs(self) -> Tuple[List[dict], List[dict]]:
        jobs, skipped = [], []
        for cfg in self.adapters:
            for cond in self.conditions:
                for rid, r in self.requests.items():
                    if r.get("target") and self.catalog.get(r["target"]) is None:
                        skipped.append({"request_id": rid, "reason": "target %s not in catalog" % r["target"]}); continue
                    comps = components_for(cond, r, self.catalog, self.order)
                    if comps is None:
                        continue
                    for rep in range(self.reps):
                        jobs.append({"config": cfg, "condition": cond, "request_id": rid, "rep": rep})
        uniq_skipped = {s["request_id"]: s for s in skipped}
        random.Random(self.seed).shuffle(jobs)
        if self.confirm:
            jobs += self._confirm_jobs()
        return jobs, list(uniq_skipped.values())

    def _confirm_jobs(self) -> List[dict]:
        """Extra repetitions for requests whose first run came out differently alone and with more installed.
        One run per request cannot tell a real change from luck; a few more on exactly those requests can."""
        p = os.path.join(self.out, "runs.jsonl")
        if not os.path.exists(p):
            return []
        first = {}
        for line in open(p, encoding="utf-8"):
            r = json.loads(line)
            if r["rep"] != 0 or r["infra_fail"] or not r.get("target"):
                continue
            first.setdefault((r["config"], r["condition"], r["request_id"]), r["score"].get("selected"))
        out, seen = [], set()
        for (cfg, cond, rid), sel in sorted(first.items()):
            if cond == "alone" or (cfg, "alone", rid) not in first:
                continue
            if bool(sel) != bool(first[(cfg, "alone", rid)]):
                for c in ("alone", cond):
                    for rep in range(1, self.confirm + 1):
                        k = (cfg, c, rid, rep)
                        if k not in seen:
                            seen.add(k)
                            out.append({"config": cfg, "condition": c, "request_id": rid, "rep": rep})
        return out

    def condition_sizes(self) -> Dict[str, int]:
        n = len(self.catalog.ids)
        out = {}
        for c in self.conditions:
            out[c] = {"none": 0, "alone": 1, "full": n}.get(c) if not c.startswith("n") else min(int(c[1:]), n)
        return out

    def fingerprint(self) -> dict:
        return {"seed": self.seed, "conditions": self.conditions, "reps": self.reps,
                "stub_sha256": [self.stubs["skill_body_sha256"], self.stubs["tool_result_sha256"]],
                "requests_sha256": self.req_doc["sha256"], "catalog_sha256": self.catalog.manifest()["sha256"],
                "configs": sorted(self.adapters), "confirm_flips": self.confirm}

    def plan(self) -> dict:
        jobs, skipped = self.jobs()
        return {"schema": "fittingroom.plan/1", "created": now(), "fittingroom_version": __version__,
                "python": platform.python_version(), "platform": platform.platform(terse=True),
                "fingerprint": self.fingerprint(), "conditions": self.conditions, "condition_sizes": self.condition_sizes(),
                "reps": self.reps, "seed": self.seed, "filler_order_sha256": sha256_text(canonical_json(self.order)),
                "stubs": self.stubs,
                "requests": {"path": os.path.basename(self.req_path), "sha256": self.req_doc["sha256"],
                             "n": len(self.requests), "source": self.req_doc.get("source"),
                             "kinds": _count(r["kind"] for r in self.requests.values())},
                "catalog": {"sha256": self.catalog.manifest()["sha256"], "n_skills": len(self.catalog.skills),
                            "n_tools": len(self.catalog.tools)},
                "configs": {cid: dict(a.describe(), harness_version=a.version()) for cid, a in self.adapters.items()},
                "n_jobs": len(jobs), "skipped_requests": skipped, "spend_cap_usd": self.cap,
                "selection_label": "selection within the observation window, not answer quality"}

    def estimate(self) -> dict:
        """Dry-run estimate: runs and cost per configuration x condition."""
        jobs, skipped = self.jobs()
        n_by = defaultdict(int)
        for j in jobs:
            n_by[(j["config"], j["condition"])] += 1
        sizes = self.condition_sizes()
        listing_full = sum(len(s.name) + len(s.listing_text) + 4 for s in self.catalog.skills) // CHARS_PER_TOKEN
        tools_full = sum(len(canonical_json(t.definition())) for t in self.catalog.tools) // CHARS_PER_TOKEN
        rows, lo_t, hi_t, unknown = [], 0.0, 0.0, False
        for (cfg, cond), n in sorted(n_by.items(), key=lambda kv: (kv[0][0], condition_rank(kv[0][1]))):
            a = self.adapters[cfg]
            frac = (sizes[cond] / max(1, len(self.catalog.ids)))
            lo, hi, basis = estimate_per_run(a.name, getattr(a, "model", None), int(listing_full * frac),
                                             int(tools_full * frac), self.prices, self.est_override)
            if lo is None:
                unknown = True
            else:
                lo_t += lo * n; hi_t += hi * n
            rows.append({"config": cfg, "condition": cond, "installed": sizes[cond], "runs": n,
                         "usd_per_run": None if lo is None else [lo, hi],
                         "usd_total": None if lo is None else [round(lo * n, 2), round(hi * n, 2)], "basis": basis})
        ex_cmd = None
        if jobs:
            j = jobs[0]
            a = self.adapters[j["config"]]
            demo_servers = {"<server>": {"command": "python3", "args": ["-I", "stub_mcp_server.py", "<server>", "<tools.json>"]}}
            with tempfile.TemporaryDirectory(prefix="fittingroom-dry-") as tmp:
                cmd, _, _ = a.command(self.requests[j["request_id"]]["text"], "<tmp>/ws", tmp,
                                      demo_servers if (self.catalog.tools and a.layout) else {},
                                      {"catalog": {}, "stubs": self.stubs})
                ex_cmd = [c.replace(tmp, "<tmp>/cfg") for c in scrub_home(cmd)]
        return {"runs": len(jobs), "rows": rows, "usd_total": None if unknown else [round(lo_t, 2), round(hi_t, 2)],
                "cost_unknown_for_some": unknown, "cap_usd": self.cap, "example_command": ex_cmd, "skipped_requests": skipped,
                "paid_configs": [c for c, a in self.adapters.items() if a.paid]}

    # ---- execution
    def _est_for(self, cfg: str, cond: str) -> float:
        obs = self.observed.get((cfg, cond)) or []
        if len(obs) >= 3:
            return 1.25 * max(obs)
        a = self.adapters[cfg]
        sizes = self.condition_sizes()
        frac = sizes[cond] / max(1, len(self.catalog.ids))
        listing = sum(len(s.name) + len(s.listing_text) + 4 for s in self.catalog.skills) // CHARS_PER_TOKEN
        tools = sum(len(canonical_json(t.definition())) for t in self.catalog.tools) // CHARS_PER_TOKEN
        lo, hi, _ = estimate_per_run(a.name, getattr(a, "model", None), int(listing * frac), int(tools * frac),
                                     self.prices, self.est_override)
        return hi if hi is not None else 0.0

    def run(self) -> dict:
        paid = [c for c, a in self.adapters.items() if a.paid]
        if paid and not self.allow_paid:
            raise SystemExit("%s is billed per token. Re-run with --allow-paid and an explicit --max-spend-usd." % ", ".join(paid))
        if paid and self.cap is None:
            raise SystemExit("paid configurations need a spend budget: --max-spend-usd")
        for c in paid:
            a = self.adapters[c]
            if a.name == "codex" and price_for(a.model or "gpt-6-astra", self.prices or {}) is None and not self.est_override:
                raise SystemExit("no price for model %r, so the budget cannot be applied; pass --prices" % a.model)
            if not self.est_override and estimate_per_run(a.name, getattr(a, "model", None), prices=self.prices)[1] is None:
                raise SystemExit("%s: no cost estimate for a run, so the budget cannot reserve for it; pass --est-cost-per-run LOW,HIGH" % c)
        os.makedirs(os.path.join(self.out, "raw"), exist_ok=True)  # only after the paid/budget checks passed
        plan_path = os.path.join(self.out, "plan.json")
        plan = self.plan()
        if os.path.exists(plan_path):
            old = json.load(open(plan_path, encoding="utf-8"))
            if old.get("fingerprint") != plan["fingerprint"]:
                raise SystemExit("%s holds a different experiment (requests, catalog, conditions, seed, stubs or configs "
                                 "changed). Use a new --out folder." % self.out)
            plan = old
        else:
            with open(plan_path, "w", encoding="utf-8") as fh:
                json.dump(scrub_home(plan), fh, indent=1)
            shutil.copyfile(self.req_path, os.path.join(self.out, "requests.frozen.json"))
            with open(os.path.join(self.out, "catalog_manifest.json"), "w", encoding="utf-8") as fh:
                json.dump(self.catalog.manifest(), fh, indent=1)
            with open(os.path.join(self.out, "catalog.json"), "w", encoding="utf-8") as fh:
                json.dump(self.catalog.to_job_dict(), fh)  # exactly the metadata the agents were shown
            if self.audit is not None:
                with open(os.path.join(self.out, "audit.json"), "w", encoding="utf-8") as fh:
                    json.dump(scrub_home(self.audit), fh, indent=1)

        self._before_runs()
        res = self._pass()
        if self.confirm and not res.get("stopped"):
            more = self._pass(confirming=True)
            res = dict(more, ran=res["ran"] + more["ran"], infra_failures=res["infra_failures"] + more["infra_failures"])
        return res

    def _pass(self, confirming: bool = False) -> dict:
        if confirming:
            self.log("extra runs for requests that came out differently alone and with more installed ...")
        runs_path = os.path.join(self.out, "runs.jsonl")
        done, attempts = set(), defaultdict(int)
        if os.path.exists(runs_path):
            for line in open(runs_path, encoding="utf-8"):
                r = json.loads(line)
                key = (r["config"], r["condition"], r["request_id"], r["rep"])
                attempts[key] += 1
                if not r["infra_fail"]:
                    done.add(key)
                if r["cost_usd"] is not None and not r["infra_fail"]:
                    self.observed[(r["config"], r["condition"])].append(r["cost_usd"])
        jobs, _ = self.jobs()
        todo = [j for j in jobs if (j["config"], j["condition"], j["request_id"], j["rep"]) not in done]
        if self.limit is not None:
            todo = todo[: self.limit]
        ledger = Ledger(os.path.join(self.out, "ledger.jsonl"), self.cap)
        self.log("%d jobs planned, %d already done, %d to run now; spent so far $%.4f (budget %s)"
                 % (len(jobs), len(done), len(todo), ledger.spent, "none" if self.cap is None else "$%.2f" % self.cap))
        out_fh = open(runs_path, "a", encoding="utf-8")
        it = iter(todo)
        counter = {"n": 0}
        results = []

        def worker():
            while True:
                with self.lock:
                    if self.stop_reason:
                        return
                    try:
                        j = next(it)
                    except StopIteration:
                        return
                    est = self._est_for(j["config"], j["condition"])
                    if not ledger.try_reserve(est):
                        self.stop_reason = "spend budget: $%.4f charged + $%.4f in flight + next run's estimate $%.4f > budget $%.2f" % (
                            ledger.spent, ledger.reserved, est, self.cap)
                        return
                    key = (j["config"], j["condition"], j["request_id"], j["rep"])
                    attempts[key] += 1
                    attempt = attempts[key]
                rec = self.execute(j, attempt)
                spent = ledger.settle(est, rec["attempt_id"], rec["cost_usd"], rec["cost_basis"], j["config"], j["condition"])
                with self.lock:
                    out_fh.write(json.dumps(rec) + "\n"); out_fh.flush()
                    results.append(rec)
                    counter["n"] += 1
                    if rec["cost_usd"] is not None and not rec["infra_fail"]:
                        self.observed[(j["config"], j["condition"])].append(rec["cost_usd"])
                    sc = rec["score"]
                    verdict = "infra:" + rec["termination"] if rec["infra_fail"] else (
                        ("correct" if sc.get("correct_negative") else "selected-other") if rec["kind"] == "negative" else
                        ("selected" if sc["selected"] else "missed:" + str(sc["miss_class"])))
                    self.log("[%d/%d] %s %s %s -> %s (%s) $%s total $%.4f" % (
                        counter["n"], len(todo), j["config"], j["condition"], j["request_id"], verdict, rec["termination"],
                        "?" if rec["cost_usd"] is None else "%.4f" % rec["cost_usd"], spent))
                    if rec["termination"] == "api_error" and self.stop_on_rate_limit:
                        self.stop_reason = "rate limit or API error in %s (re-run the same command later to resume)" % rec["attempt_id"]

        threads = [threading.Thread(target=worker, daemon=True) for _ in range(self.parallel)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        out_fh.close()
        summary = {"ran": len(results), "infra_failures": sum(1 for r in results if r["infra_fail"]),
                   "spent_usd": round(ledger.spent, 4), "stopped": self.stop_reason,
                   "cost_above_estimates_usd": round(ledger.over_estimate, 4),
                   "remaining": len(todo) - len(results)}
        self.log(json.dumps(summary))
        return summary

    def _before_runs(self) -> None:
        """Two free steps before the first run: remember the usage counts a shared Claude Code record holds for
        the tested skills (so `fittingroom usage restore` can put them back), and capture what each harness lists."""
        up = os.path.join(self.out, "usage_before.json")
        shared = [a for a in self.adapters.values() if a.name == "claude-code" and not getattr(a, "isolate", True)]
        if shared and not os.path.exists(up):
            rec = shared[0].usage_record()
            names = [s.name for s in self.catalog.skills]
            with open(up, "w", encoding="utf-8") as fh:
                json.dump({"saved": now(), "skills": {n: rec.get(n) for n in names}}, fh, indent=1)
        lp = os.path.join(self.out, "listing.json")
        if self.capture_listing and not os.path.exists(lp) and self.catalog.skills:
            from .listing import capture_for_run
            self.log("checking what each harness lists (no model calls) ...")
            try:
                rows = capture_for_run(self.adapters, self.catalog, self.conditions, self.requests, self.order, components_for, self.log)
            except Exception as e:  # never block a run on the free check
                self.log("listing capture failed: %s" % e)
                rows = []
            if rows:
                with open(lp, "w", encoding="utf-8") as fh:
                    json.dump({"schema": "fittingroom.listing/1", "captured": now(), "rows": rows}, fh, indent=1)

    def execute(self, job: dict, attempt: int) -> dict:
        a = self.adapters[job["config"]]
        req = self.requests[job["request_id"]]
        comps = components_for(job["condition"], req, self.catalog, self.order)
        sub = self.catalog.subset(comps)
        attempt_id = "%s__%s__%s__r%d__a%d" % (slug(job["config"]), job["condition"], slug(job["request_id"]), job["rep"], attempt)
        raw_rel = os.path.join("raw", attempt_id + ".jsonl")
        raw_path = os.path.join(self.out, raw_rel)
        tmp = tempfile.mkdtemp(prefix="fittingroom-", dir=safe_tmp_root())
        ws, cfg = os.path.join(tmp, "ws"), os.path.join(tmp, "cfg")
        os.makedirs(ws); os.makedirs(cfg)
        started = now()
        try:
            if a.layout:
                write_skills(ws, sub.skills, a.layout, self.stubs["skill_body"])
                servers = write_mcp(cfg, sub.tools, self.stubs["tool_result"])
            else:
                servers = {}
            payload = {"kind": req["kind"], "catalog": sub.to_job_dict(), "stubs": {"skill_body": self.stubs["skill_body"], "tool_result": self.stubs["tool_result"]}}
            cmd, env, stdin = a.command(req["text"], ws, cfg, servers, payload)
            footer = run_logged(cmd, ws, raw_path, env, stdin, timeout=a.timeout, base_env=a.base_env(),
                                header_extra={"attempt_id": attempt_id, "condition": job["condition"],
                                              "request_id": job["request_id"], "fittingroom_version": __version__})
            _scrub_raw(raw_path)
            lines = read_raw(raw_path)
            trace = finalize_termination(a.parse(lines, self.index), footer)
            server_calls = read_server_calls(cfg)
            connected = read_server_connections(cfg) if servers else None  # None: no stub servers started
            a.cleanup(trace)
        finally:
            if not self.keep:
                shutil.rmtree(tmp, ignore_errors=True)
        exposure = self._exposure(trace, sub, connected)
        shared = shared_memory_path(trace, tmp)
        if shared and trace.termination in ("completed", "turn_limit"):
            # Claude Code keeps auto-memory per folder, or per git repository when the folder is inside one. A run whose
            # memory folder is not its own can load notes saved by other runs, so it is not a clean observation.
            trace.termination = "exposure_error"
            trace.error = "the run did not have a memory folder of its own: %s" % scrub_text(shared)
        if exposure.get("mcp_failed") and trace.termination in ("completed", "turn_limit"):
            trace.termination = "exposure_error"
            trace.error = "MCP server(s) not connected: %s" % exposure["mcp_failed"]
        cost, basis = trace.cost_usd, trace.cost_basis
        if cost is None and trace.usage:
            price = price_for(trace.model_resolved or getattr(a, "model", None) or ("gpt-6-astra" if a.name == "codex" else None),
                              self.prices or {})
            if price:
                cost = round(cost_from_usage(trace.usage, price), 6)
                basis = "reported usage x list price (%s)" % price.get("source", "price table")
        sc = score(trace, req, comps)
        return {
            "schema": RUN_SCHEMA, "attempt_id": attempt_id, "config": job["config"], "adapter": a.name,
            "condition": job["condition"], "request_id": job["request_id"], "rep": job["rep"], "attempt": attempt,
            "kind": req["kind"], "target": req.get("target"), "accept": req["accept"],
            "lexical_overlap": req.get("lexical_overlap") or [],
            "n_installed": {"skills": len(sub.skills), "tools": len(sub.tools)},
            "condition_sha256": sha256_text(canonical_json(sorted(comps))),
            "raw_log": raw_rel, "raw_sha256": file_sha256(raw_path),
            "started": started, "duration_s": footer.get("duration_s"),
            "termination": trace.termination, "infra_fail": trace.termination in TERMINATIONS_INFRA, "error": trace.error,
            "turn_cap": a.describe().get("turn_cap"), "model_requested": getattr(a, "model", None),
            "model_resolved": trace.model_resolved, "harness_version": trace.harness_version,
            "calls": [c.__dict__ for c in trace.calls], "server_calls": server_calls, "exposure": exposure,
            "score": sc, "usage": trace.usage, "cost_usd": cost, "cost_basis": basis, "info": trace.info,
        }

    def _exposure(self, trace, sub: Catalog, connected: Optional[List[str]] = None) -> dict:
        ex = trace.exposed or {}
        out = {"reported": bool(ex)}
        expected_servers = {t.server for t in sub.tools}
        if expected_servers and connected is not None:
            out["stub_connected"] = list(connected)
        if ex.get("skills") is not None:
            seen = set(ex["skills"])
            expected = [s.name for s in sub.skills]
            out["skills_listed"] = len(seen)
            out["installed_missing"] = [n for n in expected if n not in seen]
            out["extra_skills"] = len(seen - set(expected))
        if ex.get("mcp_servers") is not None:
            out["mcp_failed"] = [m["name"] for m in ex["mcp_servers"] if m.get("status") not in ("connected", None)]
            listed = {m["name"] for m in ex["mcp_servers"]}
            missing = sorted(expected_servers - listed)
            if missing:
                out["mcp_failed"] = sorted(set(out["mcp_failed"]) | set(missing))
        elif expected_servers and connected is not None and trace.termination in ("completed", "turn_limit"):
            # the harness does not report MCP status (Codex): a stub server that never served
            # tools/list was not connected, so the run could not have selected its tools
            called = {c.name.split(".", 1)[0] for c in trace.calls if c.kind == "tool"}
            missing = sorted(expected_servers - set(connected) - called)
            if missing:
                out["mcp_failed"] = missing
        if ex.get("line"):
            out["line"] = ex["line"]
        return out


_IDENTITY: Optional[List[str]] = None


def identity_strings() -> List[str]:
    """The user's own identifiers that an agent may repeat in its output, longest first.

    Claude Code tells the model the signed-in account's email, and an agent drafting an issue or a
    commit may sign it with that name. Sources, all read locally and never printed: the Claude
    account email and display name (~/.claude.json), git's global user.email and user.name, the
    part of each email before the @, and anything in FITTINGROOM_SCRUB (comma-separated).
    Strings shorter than 5 characters are ignored, so short common words are never replaced."""
    global _IDENTITY
    if _IDENTITY is not None:
        return _IDENTITY
    found = set()
    try:
        d = json.load(open(os.path.join(HOME, ".claude.json"), encoding="utf-8"))
        acct = d.get("oauthAccount") or {}
        found.update(str(acct.get(k) or "") for k in ("emailAddress", "displayName"))
    except Exception:
        pass
    for key in ("user.email", "user.name"):
        try:
            import subprocess
            out = subprocess.run(["git", "config", "--global", key], capture_output=True, text=True, timeout=5).stdout.strip()
            found.add(out)
        except Exception:
            pass
    found.update(x.strip() for x in os.environ.get("FITTINGROOM_SCRUB", "").split(","))
    for x in list(found):
        if "@" in x and not x.endswith("@users.noreply.github.com"):
            found.add(x.split("@", 1)[0])
    _IDENTITY = sorted({x for x in found if len(x) >= 5 and "noreply" not in x}, key=lambda x: (-len(x), x))
    return _IDENTITY


def scrub_text(text: str) -> str:
    """Home folder -> '~', the user's identifiers -> '<user>'."""
    if HOME and HOME != "/":
        text = text.replace(HOME, "~")
    for x in identity_strings():
        if x in text:
            text = text.replace(x, "<user>")
    return text


ACCOUNT_NOTE = "[removed by fittingroom: the result of a call that listed or read the user's own account data]"


def scrub_account_data(text: str) -> str:
    """Line by line: drop `rate_limit_event` lines (they carry the account's usage figures) and replace the
    result of an Artifact `list` or `read` call. Such a call can only happen when the harness was started with
    a signed-in Artifact tool, which the clean environment prevents; this is a second line of defence."""
    out, ids, changed = [], set(), False
    for line in text.split("\n"):
        if '"rate_limit_event"' in line or '"Artifact' in line or (ids and '"tool_result"' in line):
            try:
                e = json.loads(line)
            except Exception:
                out.append(line); continue
            if isinstance(e, dict) and e.get("type") == "rate_limit_event":
                changed = True; continue
            if isinstance(e, dict) and e.get("type") == "assistant":
                for b in (e.get("message") or {}).get("content") or []:
                    if (isinstance(b, dict) and b.get("type") == "tool_use" and str(b.get("name", "")).startswith("Artifact")
                            and (b.get("input") or {}).get("action") in ("list", "read")):
                        ids.add(b.get("id"))
            elif isinstance(e, dict) and e.get("type") == "user" and isinstance((e.get("message") or {}).get("content"), list):
                hit = False
                for b in e["message"]["content"]:
                    if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") in ids:
                        b["content"] = ACCOUNT_NOTE; hit = True
                if hit:
                    if "tool_use_result" in e:
                        e["tool_use_result"] = ACCOUNT_NOTE
                    line = json.dumps(e); changed = True
        out.append(line)
    return "\n".join(out) if changed else text


def safe_tmp_root() -> Optional[str]:
    """Where run folders are made: the system temp folder, unless it sits inside a git repository or below a
    CLAUDE.md / AGENTS.md. There Claude Code would share auto-memory across runs, load that file as project
    instructions and tell the model about the repository, and Codex would read AGENTS.md. Returns None for the
    default temp folder, or another folder; exits if no clean place is found."""
    def tainted(path: str) -> Optional[str]:
        p = os.path.realpath(path)
        while True:
            for marker in (".git", "CLAUDE.md", "AGENTS.md"):
                if os.path.exists(os.path.join(p, marker)):
                    return os.path.join(p, marker)
            parent = os.path.dirname(p)
            if parent == p:
                return None
            p = parent
    first = tempfile.gettempdir()
    why = tainted(first)
    if why is None:
        return None
    for cand in ("/tmp", "/var/tmp", os.path.join(os.path.expanduser("~"), ".cache", "fittingroom")):
        try:
            os.makedirs(cand, exist_ok=True)
        except OSError:
            continue
        if os.access(cand, os.W_OK) and tainted(cand) is None:
            return cand
    raise SystemExit("the temp folder %s is inside a project (%s), so runs there would not be isolated, and no other "
                     "writable temp folder is clean. Set TMPDIR to a folder outside any git repository." % (first, why))


def shared_memory_path(trace, tmp: str) -> Optional[str]:
    """The run's reported memory folder if it is NOT derived from this run's own temp folder (see execute)."""
    mp = (getattr(trace, "info", None) or {}).get("memory_path")
    if not mp:
        return None
    own = re.sub(r"[^A-Za-z0-9]", "-", os.path.basename(tmp.rstrip("/")))
    return None if own and own in mp else mp


def _scrub_raw(raw_path: str) -> None:
    """Replace the home folder with '~' and the user's own identifiers (account email, git name)
    with '<user>' everywhere in a raw log, and remove account data (see scrub_account_data). Together with
    secret redaction this is the only change made to the agent's output, and it happens before the log is
    hashed and parsed."""
    text = open(raw_path, encoding="utf-8", errors="replace").read()
    clean = scrub_account_data(scrub_text(text))
    if clean != text:
        with open(raw_path, "w", encoding="utf-8") as fh:
            fh.write(clean)


def _count(xs) -> dict:
    d = defaultdict(int)
    for x in xs:
        d[x] += 1
    return dict(sorted(d.items()))


def restore_usage(run_dir: str, dry_run: bool = True, config_path: Optional[str] = None) -> str:
    """Put Claude Code's usage counts for the tested skills back to what they were before the run.
    Only those entries are touched; a backup of the file is written next to it first."""
    up = os.path.join(run_dir, "usage_before.json")
    if not os.path.exists(up):
        return "nothing to restore: %s has no usage_before.json (the run used a separate record, or was not Claude Code)" % run_dir
    before = json.load(open(up, encoding="utf-8"))["skills"]
    path = config_path or os.path.expanduser("~/.claude.json")
    doc = json.load(open(path, encoding="utf-8"))
    rec = doc.get("skillUsage") or {}
    changed = []
    for name, old in before.items():
        if rec.get(name) != old:
            changed.append("%s: %s -> %s" % (name, (rec.get(name) or {}).get("usageCount", 0), (old or {}).get("usageCount", 0)))
            if old is None:
                rec.pop(name, None)
            else:
                rec[name] = old
    if not changed:
        return "nothing to restore: the counts are as they were before the run"
    if dry_run:
        return "would restore %d counts (add --yes to write; close Claude Code first):\n  " % len(changed) + "\n  ".join(changed)
    shutil.copyfile(path, path + ".fittingroom-backup")
    doc["skillUsage"] = rec
    tmp = path + ".fittingroom-tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
    os.replace(tmp, path)
    return "restored %d counts (backup: %s.fittingroom-backup)" % (len(changed), os.path.basename(path))
