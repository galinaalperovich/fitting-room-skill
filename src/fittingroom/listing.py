"""Capture the skill listing a harness actually sends to its model. No model is called.

A local stand-in server takes the place of the model API. The harness is started exactly as in a
real run (same command, flags and temporary folder), its first model request is read, and a canned
reply ends the run. Nothing reaches Anthropic or OpenAI, request headers are never stored, and the
request body is only parsed for the skill listing, never saved.

Why it matters: both harnesses cap the listing. Past the cap Claude Code keeps every name but drops
descriptions, and Codex shortens descriptions and then drops skills. A skill whose description was
never shown cannot be picked for what it says.

Adapted from closet-full-of-skills/listing/capture.py and analyze_listing.py.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List, Optional

from .catalog import Catalog
from .workspace import write_skills

PROBE = "Say ok."
_SSE = [("message_start", {"type": "message_start", "message": {"id": "msg_capture", "type": "message", "role": "assistant", "model": "capture",
                                                                 "content": [], "stop_reason": None, "stop_sequence": None,
                                                                 "usage": {"input_tokens": 1, "output_tokens": 1}}}),
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ok"}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 1}}),
        ("message_stop", {"type": "message_stop"})]


class CaptureServer:
    """Records request bodies in memory. `take()` returns and clears them."""

    def __init__(self):
        bodies: List[dict] = []
        lock = threading.Lock()

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(404); self.end_headers()

            def _json(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                try:
                    req = json.loads(raw)
                except Exception:
                    req = None
                if self.path.endswith("/count_tokens"):
                    return self._json(200, {"input_tokens": 100})
                if isinstance(req, dict):
                    with lock:
                        bodies.append(req)
                if self.path.endswith("/messages"):
                    if req and req.get("stream"):
                        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
                        for ev, d in _SSE:
                            self.wfile.write(("event: %s\ndata: %s\n\n" % (ev, json.dumps(d))).encode())
                        return
                    return self._json(200, {"id": "msg_capture", "type": "message", "role": "assistant", "model": "capture",
                                            "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
                                            "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}})
                return self._json(400, {"error": {"type": "invalid_request_error", "message": "capture only"}})

        self._bodies, self._lock = bodies, lock
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def take(self) -> List[dict]:
        with self._lock:
            out = list(self._bodies)
            del self._bodies[:]
        return out

    def close(self):
        self.srv.shutdown(); self.srv.server_close()


# --------------------------------------------------------------------------- parsing
def _texts(body: dict):
    sysm = body.get("system")
    for p in ([sysm] if isinstance(sysm, str) else sysm or []):
        yield p if isinstance(p, str) else p.get("text", "") or ""
    if isinstance(body.get("instructions"), str):
        yield body["instructions"]
    for m in (body.get("messages") or []) + (body.get("input") or []):
        if not isinstance(m, dict):
            continue
        c = m.get("content", "")
        for p in ([c] if isinstance(c, str) else c or []):
            yield p if isinstance(p, str) else (p.get("text", "") or "") if isinstance(p, dict) else ""


CLAUDE_MARK = "The following skills are available for use with the Skill tool:"


def parse_claude_listing(body: dict) -> Optional[Dict[str, str]]:
    """{skill name: description shown ('' = name only)}; None if the request holds no listing."""
    for t in _texts(body):
        k = t.find(CLAUDE_MARK)
        if k < 0:
            continue
        out = {}
        for line in t[k:].split("\n")[1:]:
            if line.startswith("- "):
                e = line[2:]
                name, _, desc = e.partition(": ")
                out[name.strip()] = desc.strip()
            elif out and line.strip() == "":
                break
        return out
    return None


def parse_codex_listing(body: dict) -> Optional[Dict[str, str]]:
    best = None
    for t in _texts(body):
        for m0 in re.finditer(r"(?m)^### Available skills[ \t]*$", t):  # the heading itself, not prose that quotes it
            out = {}
            for line in t[m0.end():].split("\n"):
                if line.startswith("#"):
                    break
                m = re.match(r"- ([^:(]+?)\s*\(file: [^)]*\)\s*$", line)  # a name with no description
                if m:
                    out[m.group(1).strip()] = ""
                    continue
                m = re.match(r"- ([^:]+): (.*)$", line)
                if m:
                    out[m.group(1).strip()] = re.sub(r"\s*\(file: [^)]*\)\s*$", "", m.group(2)).strip()
            if best is None or len(out) > len(best):
                best = out
    return best


def status_of(shown: Optional[str], installed: str) -> str:
    """One of: not listed, name only, description cut, described."""
    if shown is None:
        return "not listed"
    if not shown:
        return "name only"
    inst = len(" ".join(installed.split()))
    if inst and len(shown) < 0.8 * min(inst, 1536):  # Claude Code itself caps one description at 1,536 characters
        return "description cut"
    return "described"


# --------------------------------------------------------------------------- one capture
def capture_once(adapter, catalog: Catalog, server: CaptureServer, timeout: int = 120) -> Optional[Dict[str, str]]:
    """Start the harness on a temporary folder holding `catalog`'s skills and return the listing it sent."""
    if not hasattr(adapter, "capture_command"):
        return None
    from .runner import safe_tmp_root
    tmp = tempfile.mkdtemp(prefix="fittingroom-", dir=safe_tmp_root())
    ws, cfg = os.path.join(tmp, "ws"), os.path.join(tmp, "cfg")
    os.makedirs(ws); os.makedirs(cfg)
    try:
        write_skills(ws, catalog.skills, adapter.layout, "Placeholder.")
        cmd, env, stdin = adapter.capture_command(PROBE, ws, cfg, server.port)
        base = adapter.base_env() if hasattr(adapter, "base_env") else None
        full_env = dict(os.environ if base is None else base); full_env.update(env)
        server.take()
        try:
            subprocess.run(cmd, cwd=ws, env=full_env, capture_output=True, text=True, timeout=timeout,
                           input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL)
        except (subprocess.TimeoutExpired, OSError):
            pass
        bodies = server.take()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    parse = parse_claude_listing if adapter.layout == "claude" else parse_codex_listing
    best = None
    for b in sorted(bodies, key=lambda b: -len(json.dumps(b))):  # the main request carries the most text
        got = parse(b)
        if got is not None:
            best = got
            break
    if best is None and bodies:
        return {}  # the harness sent a request with no skill listing at all
    return best


def summarize(listing: Dict[str, str], catalog: Catalog) -> dict:
    names = {s.name: s for s in catalog.skills}
    per = {}
    for n, s in names.items():
        shown = listing.get(n)
        per[n] = {"status": status_of(shown, s.listing_text), "chars_shown": len(shown or ""),
                  "chars_installed": len(" ".join(s.listing_text.split()))}
    counts = {}
    for v in per.values():
        counts[v["status"]] = counts.get(v["status"], 0) + 1
    return {"entries": len(listing), "entries_with_description": sum(1 for v in listing.values() if v),
            "harness_own_entries": len([k for k in listing if k not in names]),
            "listing_chars": sum(len(k) + len(v) + 4 for k, v in listing.items()),
            "installed": len(names), "counts": counts, "skills": per}


def capture_collection(adapter, catalog: Catalog, timeout: int = 120) -> Optional[dict]:
    """The listing for the whole collection (the free `fittingroom listing` check)."""
    server = CaptureServer()
    try:
        got = capture_once(adapter, catalog, server, timeout)
    finally:
        server.close()
    return None if got is None else summarize(got, catalog)


def capture_for_run(adapters: dict, catalog: Catalog, conditions: List[str], requests: dict, order: List[str],
                    components_for, log=print) -> List[dict]:
    """One row per configuration x condition x target skill: how the target was listed.
    `full` and `none` need one capture each; `alone` and the sizes in between need one per target skill,
    because the installed set depends on the target."""
    targets = sorted({r["target"] for r in requests.values() if r.get("target", "").startswith("skill:")}) if requests else []
    rows: List[dict] = []
    server = CaptureServer()
    try:
        for cid, a in adapters.items():
            if not hasattr(a, "capture_command") or not catalog.skills:
                continue
            for cond in conditions:
                if cond == "none":
                    continue
                cache = None
                for t in targets:
                    comps = components_for(cond, {"target": t}, catalog, order)
                    if cond == "full" and cache is not None:
                        s = cache
                    else:
                        got = capture_once(a, catalog.subset(comps), server)
                        if got is None:
                            log("listing capture: no request captured for %s %s" % (cid, cond))
                            break
                        s = summarize(got, catalog.subset(comps))
                        if cond == "full":
                            cache = s
                    name = t.split(":", 1)[1]
                    me = s["skills"].get(name, {"status": "not listed", "chars_shown": 0, "chars_installed": 0})
                    rows.append({"config": cid, "condition": cond, "target": t, "status": me["status"],
                                 "chars_shown": me["chars_shown"], "chars_installed": me["chars_installed"],
                                 "entries": s["entries"], "entries_with_description": s["entries_with_description"],
                                 "installed_skills": s["installed"], "listing_chars": s["listing_chars"], "counts": s["counts"]})
    finally:
        server.close()
    return rows
