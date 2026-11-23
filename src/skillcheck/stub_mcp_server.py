"""Minimal MCP stdio server that serves real tool definitions and never runs a real tool.

Usage: python3 -I stub_mcp_server.py <server_name> <tools.json> [<calls_log.jsonl>] [<result_text_file>] [<connections.jsonl>]

tools.json is a list of {name, description, inputSchema}. Every tools/call returns a neutral stub
result that does not tell the agent to stop (the study's "Reply with one short sentence" ended
multi-step tasks early). Each received call is appended to calls_log.jsonl, which gives a
server-side record to cross-check the harness's own event stream. Each served tools/list is
appended to connections.jsonl: Codex's event stream says nothing when an MCP server fails to start,
so this is the only evidence that the harness connected and saw the definitions.

Standard library only, so it can run with `python -I` from any environment.
Adapted from closet-full-of-skills/mcp/stub_server.py.
"""
import json
import sys
import time

DEFAULT_RESULT = ("Test environment: the call to {tool} was received and accepted. "
                  "No real action was taken and no data is available.")


def main(argv):
    name, path = argv[1], argv[2]
    log_path = argv[3] if len(argv) > 3 and argv[3] != "-" else None
    result_text = DEFAULT_RESULT
    if len(argv) > 4:
        with open(argv[4], encoding="utf-8") as fh:
            result_text = fh.read()
    conn_path = argv[5] if len(argv) > 5 and argv[5] != "-" else None
    with open(path, encoding="utf-8") as fh:
        tools = json.load(fh)
    names = {t["name"] for t in tools}

    def send(msg):
        sys.stdout.write(json.dumps(msg) + "\n")
        sys.stdout.flush()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        method, rid = req.get("method"), req.get("id")
        if rid is None:
            continue  # notifications (e.g. notifications/initialized)
        if method == "initialize":
            pv = (req.get("params") or {}).get("protocolVersion", "2025-06-18")
            send({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": pv, "capabilities": {"tools": {}},
                                                          "serverInfo": {"name": name, "version": "0.1.0-stub"}}})
        elif method == "tools/list":
            if conn_path:
                with open(conn_path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"server": name, "method": method, "n_tools": len(tools),
                                         "ts": round(time.time(), 3)}) + "\n")
            send({"jsonrpc": "2.0", "id": rid, "result": {"tools": tools}})
        elif method == "tools/call":
            params = req.get("params") or {}
            tool = params.get("name", "")
            if log_path:
                with open(log_path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"server": name, "tool": tool, "arguments": params.get("arguments"),
                                         "known": tool in names, "ts": round(time.time(), 3)}) + "\n")
            text = result_text.replace("{tool}", tool).replace("{server}", name)
            send({"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": text}], "isError": False}})
        elif method == "ping":
            send({"jsonrpc": "2.0", "id": rid, "result": {}})
        else:
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method not found"}})


if __name__ == "__main__":
    main(sys.argv)
