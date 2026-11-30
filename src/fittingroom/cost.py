"""Prices, per-run cost, dry-run estimates and the spend ledger with a hard cap.

Cost bases, in order of preference, recorded on every run:
  * computed from reported usage x a price table (Codex, custom agents that report usage)
  * reported by the harness (Claude Code's total_cost_usd: a list-price estimate; on a Claude plan
    nothing is billed per token)
  * not reported (the cap cannot see it; the report says so)
"""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Dict, Optional, Tuple

# USD per 1M tokens. Add your own with --prices prices.json (same shape).
# usage_style "openai": input_tokens INCLUDES cached and cache-write tokens (Codex, Chat Completions), and
#   output_tokens INCLUDES reasoning tokens (Codex also reports reasoning_output_tokens; it is not added again).
#   Both match the recorded Codex 0.160.0 runs in tests/fixtures (input - cached - cache_write = 9-12 tokens).
# usage_style "anthropic": input_tokens EXCLUDES cache_creation_input_tokens and cache_read_input_tokens.
PRICES = {
    "gpt-6-astra": {"usage_style": "openai", "input": 10.0, "cached": 1.0, "cache_write": 12.5, "output": 50.0,
                    "source": "developers.openai.com/api/docs/models/gpt-6-astra (checked 2026-11-20)"},
    "claude-opus-5-5": {"usage_style": "anthropic", "input": 4.0, "cache_write": 5.0, "cached": 0.20, "output": 20.0,
                        "source": "Anthropic model table (cached 2026-11-03); cache write assumed 1.25x input (5-minute TTL)"},
    "claude-sonnet-5-5": {"usage_style": "anthropic", "input": 2.0, "cache_write": 2.5, "cached": 0.10, "output": 10.0,
                          "source": "Anthropic model table (cached 2026-11-03); cache write assumed 1.25x input (5-minute TTL)"},
    "claude-haiku-5-5": {"usage_style": "anthropic", "input": 0.10, "cache_write": 0.125, "cached": 0.01, "output": 0.50,
                         "source": "Anthropic model table (cached 2026-11-03), prompts up to 100K tokens; cache write 1.25x and "
                                   "cache read 0.1x input are assumptions"},
}

# Measured per-run cost in the closet-full-of-skills study (list price; Claude Code 2.1.328, Codex 0.160.0).
# Used only for dry-run estimates and for the cap before a configuration has its own measurements.
EMPIRICAL = {
    ("claude-code", "haiku"): (0.002, 0.009),
    ("claude-code", "sonnet"): (0.03, 0.14),
    ("codex", "gpt-6-astra"): (0.19, 0.35),
}
CODEX_MODEL = {"base_prompt_tokens": 18100, "requests_per_run": 4.1, "output_tokens": 385, "tooldef_load": (0.82, 1.0)}


def load_prices(path: Optional[str]) -> Dict[str, dict]:
    p = dict(PRICES)
    if path:
        p.update(json.load(open(path, encoding="utf-8")))
    return p


def price_for(model: Optional[str], prices: Dict[str, dict]) -> Optional[dict]:
    if not model:
        return None
    if model in prices:
        return prices[model]
    for k, v in prices.items():  # e.g. 'gpt-6-astra-2026-10-01' -> 'gpt-6-astra'
        if model.startswith(k):
            return v
    return None


def cost_from_usage(usage: dict, price: dict) -> float:
    """USD for one run's summed usage. See usage_style above for what input_tokens contains."""
    if price.get("usage_style") == "anthropic":
        return ((usage.get("input_tokens", 0) or 0) * price["input"] +
                (usage.get("cache_creation_input_tokens", 0) or 0) * price.get("cache_write", price["input"]) +
                (usage.get("cache_read_input_tokens", 0) or 0) * price.get("cached", price["input"]) +
                (usage.get("output_tokens", 0) or 0) * price["output"]) / 1e6
    inp = usage.get("input_tokens", 0) or 0
    ca = usage.get("cached_input_tokens", 0) or 0
    cw = usage.get("cache_write_input_tokens", 0) or 0
    out = usage.get("output_tokens", 0) or 0
    unc = max(0, inp - ca - cw)
    return (unc * price["input"] + ca * price.get("cached", price["input"]) +
            cw * price.get("cache_write", price["input"]) + out * price["output"]) / 1e6


def estimate_per_run(adapter_name: str, model: Optional[str], listing_tokens: int = 0, tooldef_tokens: int = 0,
                     prices: Optional[dict] = None, override: Optional[Tuple[float, float]] = None) -> Tuple[Optional[float], Optional[float], str]:
    """(low, high, basis) in USD for one run, before any run of this configuration exists."""
    if override:
        return override[0], override[1], "user-supplied --est-cost-per-run"
    if adapter_name in ("mock",):
        return 0.0, 0.0, "mock agent: no model calls"
    m = (model or "").lower()
    if adapter_name == "claude-code":
        for fam in ("haiku", "sonnet"):
            if fam in m or (not m and fam == "sonnet"):
                lo, hi = EMPIRICAL[("claude-code", fam)]
                return lo, hi, "measured per-run range in the study (Claude Code 2.1.328, up to 1,020 skills / 791 tools)"
        return None, None, "no measurement for this model; pass --est-cost-per-run LOW,HIGH"
    if adapter_name == "codex":
        price = price_for(model or "gpt-6-astra", prices or PRICES)
        if not price:
            return None, None, "no price for model %r; pass --prices" % model
        lo_m, hi_m = EMPIRICAL[("codex", "gpt-6-astra")]
        scale = price["cache_write"] / PRICES["gpt-6-astra"]["cache_write"]
        k = CODEX_MODEL["requests_per_run"]
        def modelled(load):
            P = CODEX_MODEL["base_prompt_tokens"] + load * tooldef_tokens + min(listing_tokens, 10000)
            return P * (price["cache_write"] + (k - 1) * price["cached"]) / 1e6 + CODEX_MODEL["output_tokens"] * price["output"] / 1e6
        lo = max(lo_m * scale, modelled(CODEX_MODEL["tooldef_load"][0]) * 0.8)
        hi = max(hi_m * scale, modelled(CODEX_MODEL["tooldef_load"][1]))
        return round(lo, 4), round(hi, 4), ("study measurements ($0.19-0.35/run) and its cost model: base 18.1K tokens + "
                                            "tool definitions + skill listing (<=10K), written to cache once, read back "
                                            "~3 times, plus ~385 output tokens")
    return None, None, "custom agent: cost unknown until it reports usage; pass --est-cost-per-run"


class Ledger:
    """Append-only spend ledger (ledger.jsonl) with reservations for runs in flight.

    This is a budget for *starting* runs, not a hard limit on spend: a run starts only if
    spent + reserved (estimates of runs in flight) + its own estimate fit under the cap. A run can cost more
    than its estimate, so the total can end above the cap by what the runs in flight cost beyond their
    estimates (at most `parallel` runs). A run that reports no cost is charged at its estimate, so unknown
    costs still count. For a hard limit, set one with the provider (for example an OpenAI project budget).
    """

    def __init__(self, path: str, cap_usd: Optional[float]):
        self.path = path
        self.cap = cap_usd
        self.lock = threading.Lock()
        self.spent = 0.0
        self.reserved = 0.0
        self.unreported = 0
        self.over_estimate = 0.0
        if os.path.exists(path):
            for line in open(path, encoding="utf-8"):
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                self.spent += r.get("charged_usd", r.get("cost_usd") or 0.0) or 0.0
                self.unreported += 0 if r.get("cost_usd") is not None else 1

    def try_reserve(self, est: float) -> bool:
        with self.lock:
            if self.cap is not None and self.spent + self.reserved + est > self.cap + 1e-12:
                return False
            self.reserved += est
            return True

    def settle(self, est: float, attempt_id: str, cost: Optional[float], basis: str, config: str, condition: str) -> float:
        with self.lock:
            self.reserved = max(0.0, self.reserved - est)
            charged = est if cost is None else cost  # unknown cost: count the estimate, never zero
            self.spent += charged
            if cost is None:
                self.unreported += 1
            elif cost > est:
                self.over_estimate += cost - est
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"attempt_id": attempt_id, "config": config, "condition": condition, "cost_usd": cost,
                                     "charged_usd": round(charged, 6), "estimate_usd": round(est, 6), "basis": basis,
                                     "cumulative_usd": round(self.spent, 6), "cap_usd": self.cap, "ts": round(time.time(), 3)}) + "\n")
            return self.spent
