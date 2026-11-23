"""Runs one custom-agent call in its own process: python worker.py --agent SPEC --job JOB.json

SPEC is 'path/to/file.py:function' or 'package.module:function'. The function gets
(request, AgentCatalog, RunContext) - or (request, AgentCatalog) if it takes two parameters - and
its events are written as JSON lines to stdout, which fittingroom saves as the raw log.
Anything the agent itself prints goes to stderr, so it cannot corrupt the event stream.

This file only needs agent_api.py next to it, so it can run under any Python 3.9+ interpreter
(for example the one where LangGraph is installed) without installing fittingroom there.
"""
import argparse
import importlib
import importlib.util
import inspect
import json
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fittingroom.agent_api import AgentCatalog, RunContext  # noqa: E402


def load_callable(spec: str):
    target, _, fn = spec.rpartition(":")
    if not target or not fn:
        raise SystemExit("agent spec must look like 'file.py:function' or 'module:function', got %r" % spec)
    if target.endswith(".py") or os.sep in target:
        path = os.path.abspath(target)
        sys.path.insert(0, os.path.dirname(path))
        mod_spec = importlib.util.spec_from_file_location("fittingroom_user_agent", path)
        mod = importlib.util.module_from_spec(mod_spec)
        mod_spec.loader.exec_module(mod)
    else:
        mod = importlib.import_module(target)
    return getattr(mod, fn)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", required=True)
    ap.add_argument("--job", required=True)
    a = ap.parse_args(argv)
    job = json.load(open(a.job, encoding="utf-8"))
    real_out = sys.stdout
    sys.stdout = sys.stderr  # the agent's own prints must not mix with events
    ctx = RunContext(job, out=real_out)
    catalog = AgentCatalog(job.get("catalog") or {}, job.get("stubs"))
    try:
        fn = load_callable(a.agent)
        nparams = len([p for p in inspect.signature(fn).parameters.values()
                       if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) and p.default is p.empty])
        out = fn(job["request"], catalog, ctx) if nparams >= 3 else fn(job["request"], catalog)
    except Exception as ex:
        ctx.emit({"type": "error", "error_type": type(ex).__name__, "message": str(ex)[:1000],
                  "traceback": traceback.format_exc()[-3000:]})
        return 1
    meta = {}
    calls = out
    if isinstance(out, dict):
        meta = out; calls = out.get("calls")
    if calls and ctx.recorded == 0:  # calls returned at the end instead of recorded as they happened
        for k, c in enumerate(calls):
            if isinstance(c, (list, tuple)):
                c = {"name": c[0], "args": c[1] if len(c) > 1 else {}}
            elif isinstance(c, str):
                c = {"name": c}
            ctx.record_call(c["name"], c.get("args") or {}, c.get("step", k), c.get("kind"))
    if meta.get("usage"):
        ctx.add_usage(meta["usage"], meta.get("model"))
    if meta.get("cost_usd") is not None:
        ctx.set_cost(meta["cost_usd"], meta.get("cost_basis", "reported by the custom agent"))
    ctx.emit({"type": "result", "termination": meta.get("termination", "completed"),
              "usage": ctx.usage or None, "model": meta.get("model") or ctx.model_resolved,
              "cost_usd": ctx.cost_usd, "cost_basis": ctx.cost_basis, "info": meta.get("info")})
    return 0


if __name__ == "__main__":
    sys.exit(main())
