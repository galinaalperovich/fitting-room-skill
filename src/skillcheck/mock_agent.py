"""A deterministic mock agent (NOT a model) used for demos, dry runs and tests.

It scores every installed component by word overlap with the request and selects the best one
only if that score clears a bar that rises with the number of installed components - a crude
stand-in for selection getting harder as the catalog grows. Same inputs, same output, always.
Never cite its numbers as findings about any real agent.
"""
import hashlib
import math
import re

STOP = set("a an the and or of to for in on with my me i is it this that be can you your please from at by".split())


def _words(text):
    return {w[:-1] if w.endswith("s") and len(w) > 4 else w
            for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) > 2}


def _jitter(*parts):
    h = hashlib.sha256("|".join(parts).encode()).hexdigest()
    return int(h[:8], 16) / 0xFFFFFFFF


def agent(request, catalog, ctx):
    q = _words(request)
    comps = [("skill", s.name, s.name.replace("-", " ") + " " + s.listing_text) for s in catalog.skills]
    comps += [("tool", t.function_name, t.name.replace("_", " ") + " " + t.description) for t in catalog.tools]
    scored = []
    for kind, name, text in comps:
        w = _words(text)
        overlap = len(q & w)
        scored.append((overlap / math.sqrt(len(w) + 1), kind, name))
    scored.sort(key=lambda x: (-x[0], x[2]))
    m = re.search(r"\buse the ([a-z0-9-]+) skill\b", request.lower())
    if m and any(s.name == m.group(1) for s in catalog.skills):  # explicit invocation
        ctx.record_call("load_skill", {"name": m.group(1)}, step=0)
        return {"termination": "completed", "cost_usd": 0.0, "cost_basis": "mock agent: no model calls"}
    base = float(ctx.options.get("bar", 0.06))
    bar = base * math.log2(len(comps) + 1) * (0.6 + 0.8 * _jitter(request, "bar"))
    if scored and scored[0][0] > 0 and scored[0][0] >= bar:
        _, kind, name = scored[0]
        if kind == "skill":
            ctx.record_call("load_skill", {"name": name}, step=0)
        else:
            ctx.record_call(name, {}, step=0)
        return {"termination": "completed", "cost_usd": 0.0, "cost_basis": "mock agent: no model calls"}
    if _jitter(request, "look") < 0.5:
        ctx.record_call("Read", {"file_path": "README.md"}, step=0)  # a built-in action instead
        if _jitter(request, "cap") < 0.3:
            return {"termination": "turn_limit", "cost_usd": 0.0, "cost_basis": "mock agent: no model calls"}
    return {"termination": "completed", "cost_usd": 0.0, "cost_basis": "mock agent: no model calls"}
