"""Opt-in: start each stdio MCP server in a config, ask for tools/list, save the definitions.

THIS RUNS THE SERVERS' CODE (whatever `command` says). It is only needed when you have an MCP
config but no tool-definition file; everything else in fittingroom works from the saved JSON and
serves it from a stub server. HTTP/SSE servers are skipped (listed in the output).
"""
from __future__ import annotations

import json
import os
import select
import subprocess
import time
from typing import Dict, List


def _rpc(proc, msg: dict) -> None:
    proc.stdin.write(json.dumps(msg) + "\n")
    proc.stdin.flush()


def _read_reply(proc, want_id: int, deadline: float) -> dict:
    while time.time() < deadline:
        r, _, _ = select.select([proc.stdout], [], [], max(0.0, deadline - time.time()))
        if not r:
            break
        line = proc.stdout.readline()
        if not line:
            break
        try:
            msg = json.loads(line)
        except Exception:
            continue  # servers sometimes log to stdout
        if msg.get("id") == want_id:
            return msg
    raise TimeoutError("no reply to request %d" % want_id)


def snapshot_server(name: str, cfg: dict, timeout: float = 20.0) -> List[dict]:
    env = dict(os.environ)
    env.update({k: str(v) for k, v in (cfg.get("env") or {}).items()})
    proc = subprocess.Popen([cfg["command"]] + list(cfg.get("args") or []), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, env=env, cwd=cfg.get("cwd"))
    deadline = time.time() + timeout
    try:
        _rpc(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "fittingroom", "version": "0.1"}}})
        _read_reply(proc, 1, deadline)
        _rpc(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        tools, cursor, rid = [], None, 2
        while True:
            params = {"cursor": cursor} if cursor else {}
            _rpc(proc, {"jsonrpc": "2.0", "id": rid, "method": "tools/list", "params": params})
            res = _read_reply(proc, rid, deadline).get("result") or {}
            tools += res.get("tools") or []
            cursor = res.get("nextCursor")
            rid += 1
            if not cursor:
                break
        return [{"name": t["name"], "description": t.get("description", ""), "inputSchema": t.get("inputSchema") or {}} for t in tools]
    finally:
        proc.kill()
        proc.wait()


def snapshot(config: Dict[str, dict], timeout: float = 20.0) -> dict:
    out, skipped, failed = {}, [], {}
    for name, cfg in sorted(config.items()):
        if "command" not in cfg:
            skipped.append(name)
            continue
        try:
            out[name] = snapshot_server(name, cfg, timeout)
        except Exception as ex:
            failed[name] = repr(ex)[:200]
    return {"tools": out, "skipped_non_stdio": skipped, "failed": failed}
