"""Loading tool definitions from user-supplied JSON files.

Accepted shapes:
- Mapping of server name to a list of tools, or to {"tools": [...]}.
- A raw MCP tools/list result: {"tools": [...]}.
- A JSON-RPC response wrapping that result: {"result": {"tools": [...]}}.
- A bare list of tools.

Raw shapes carry no server name; they are returned under the key None
and matched to a server by the caller.
"""

from __future__ import annotations

import json
from pathlib import Path


def _valid_tools(value: object, where: str, problems: list[str]) -> list[dict] | None:
    if not isinstance(value, list):
        problems.append(f"{where}: tools value is not a list; ignored.")
        return None
    tools: list[dict] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]:
            problems.append(f"{where}: tool entry {index} has no name; skipped.")
            continue
        tools.append(item)
    return tools


def _extract(data: object, where: str, problems: list[str]) -> dict[str | None, list[dict]]:
    if isinstance(data, list):
        tools = _valid_tools(data, where, problems)
        return {None: tools} if tools is not None else {}
    if not isinstance(data, dict):
        problems.append(f"{where}: top level is not an object or list; ignored.")
        return {}
    # A JSON-RPC response wraps the tools/list result.
    result = data.get("result")
    if isinstance(result, dict) and "tools" in result:
        tools = _valid_tools(result.get("tools"), where, problems)
        return {None: tools} if tools is not None else {}
    # A raw tools/list result has a tools list of named tool objects.
    raw = data.get("tools")
    if isinstance(raw, list) and all(
        isinstance(item, dict) and isinstance(item.get("name"), str) for item in raw
    ):
        tools = _valid_tools(raw, where, problems)
        return {None: tools} if tools is not None else {}
    # Otherwise treat it as a mapping of server name to tools.
    extracted: dict[str | None, list[dict]] = {}
    for server_name, value in data.items():
        if isinstance(value, dict) and "tools" in value:
            tools = _valid_tools(value.get("tools"), f"{where} server {server_name}", problems)
        else:
            tools = _valid_tools(value, f"{where} server {server_name}", problems)
        if tools is not None:
            extracted[str(server_name)] = tools
    if not extracted and not problems:
        problems.append(f"{where}: no tool definitions found; ignored.")
    return extracted


def load_tools_files(
    paths: list[Path],
) -> tuple[dict[str | None, list[dict]], list[str]]:
    # Later files win per tool name so corrections can override earlier data.
    merged: dict[str | None, dict[str, dict]] = {}
    problems: list[str] = []
    for path in paths:
        where = path.name or str(path)
        if path.is_dir():
            problems.append(f"{where}: path is a directory, not a tools file.")
            continue
        if not path.is_file():
            problems.append(f"{where}: file does not exist.")
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except OSError as exc:
            problems.append(f"{where}: cannot read file: {exc.strerror or exc}.")
            continue
        except (ValueError, UnicodeDecodeError):
            problems.append(f"{where}: not valid JSON; ignored.")
            continue
        for server_name, tools in _extract(data, where, problems).items():
            bucket = merged.setdefault(server_name, {})
            for tool in tools:
                bucket[tool["name"]] = tool
    return {name: list(bucket.values()) for name, bucket in merged.items()}, problems
