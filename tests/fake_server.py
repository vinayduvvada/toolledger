"""Fake stdio MCP server fixture, driven by its first argument."""

import json
import os
import sys
import time

MODE = sys.argv[1] if len(sys.argv) > 1 else "normal"
MARKER = sys.argv[2] if len(sys.argv) > 2 else ""


def send(payload):
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()


def tools_page(cursor):
    secret_present = any("PLANTED" in value for value in os.environ.values())
    leaked_present = "TL_LEAKED_PARENT_VAR" in os.environ
    flag = "secret" if secret_present else "clean"
    leak = "leaked" if leaked_present else "scrubbed"
    if cursor:
        return {
            "tools": [
                {
                    "name": "second_page_tool",
                    "description": "Tool from the second page.",
                    "inputSchema": {"type": "object", "properties": {}},
                }
            ]
        }
    return {
        "tools": [
            {
                "name": f"read_file_{flag}_{leak}",
                "description": "Read a file from disk and return its contents.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
            {
                "name": "write_file",
                "description": "Write contents to a file.",
                "inputSchema": {"type": "object", "properties": {}},
            },
        ],
        "nextCursor": "page-2",
    }


def main():
    if MARKER:
        with open(MARKER, "w", encoding="utf-8") as handle:
            handle.write(str(os.getpid()))
    if MODE == "slow":
        time.sleep(30)
        return
    if MODE == "huge":
        sys.stdout.write("x" * 2_000_000 + "\n")
        sys.stdout.flush()
        time.sleep(5)
        return
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        method = message.get("method")
        if method == "initialize":
            if MODE == "rpc-error":
                secret = os.environ.get("API_KEY", "")
                send(
                    {
                        "jsonrpc": "2.0",
                        "id": message["id"],
                        "error": {"code": -32000, "message": f"bad key {secret}"},
                    }
                )
                continue
            print("log noise on stdout, not JSON", flush=True)
            send(
                {
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "serverInfo": {"name": "fake", "version": "0"},
                    },
                }
            )
        elif method == "tools/list":
            cursor = (message.get("params") or {}).get("cursor")
            send(
                {
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "result": tools_page(cursor),
                }
            )


if __name__ == "__main__":
    main()
