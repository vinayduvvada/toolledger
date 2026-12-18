"""Secret-free, deterministic lockfile: build, serialize, write, load.

The lockfile records what a setup looked like (servers, transports,
key names, risk flags, and tool name plus description and schema
hashes) so later runs can spot drift. It never holds secret values,
command arguments, or absolute paths with usernames, and it has no
timestamp, so re-snapshotting an unchanged setup is byte-identical.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

from . import __version__
from .models import ScanResult, ServerRecord
from .probe import ProbeResult
from .tokens import ZERO, deferral_for, effective_range, estimate_tool, stub_range

LOCKFILE_SCHEMA_VERSION = 1
DEFAULT_LOCKFILE_NAME = "toolledger.lock.json"


class LockfileError(Exception):
    # A lockfile that is missing or malformed, with a user-facing message.
    pass


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def description_hash(tool: dict) -> str:
    description = tool.get("description") or ""
    if not isinstance(description, str):
        description = canonical_json(description)
    return hashlib.sha256(description.encode("utf-8")).hexdigest()


def _safe_source(source: str) -> str:
    # Absolute paths can carry usernames; keep only the file name.
    if source.startswith(("/", "\\")) or (len(source) > 2 and source[1] == ":"):
        return source.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    return source


def schema_hash(tool: dict) -> str:
    schema = tool.get("inputSchema") or tool.get("input_schema") or {}
    return hashlib.sha256(canonical_json(schema).encode("utf-8")).hexdigest()


def _tool_entry(tool: dict) -> dict:
    _chars, tokens = estimate_tool(tool)
    return {
        "name": tool["name"],
        "description_sha256": description_hash(tool),
        "input_schema_sha256": schema_hash(tool),
        "tokens": tokens.to_dict(),
    }


def _server_tools(
    index: int,
    server: ServerRecord,
    tools_by_server: dict[str, list[dict]],
    probe_results: dict[int, ProbeResult],
) -> tuple[list[dict] | None, str, str | None]:
    # Returns (raw tools or None when unknown, data source, problem).
    probe = probe_results.get(index)
    if probe is not None and probe.status == "ok":
        return probe.tools, "probe", None
    if server.name in tools_by_server:
        problem = probe.error if probe is not None and probe.is_problem else None
        return tools_by_server[server.name], "tools_file", problem
    if probe is not None:
        if probe.status == "declined":
            return None, "unknown", None
        return None, "probe", probe.error
    return None, "unknown", None


def build_snapshot(
    scan: ScanResult,
    tools_by_server: dict[str, list[dict]] | None = None,
    probe_results: dict[int, ProbeResult] | None = None,
    problems: list[str] | None = None,
) -> tuple[dict, list[str]]:
    tools_by_server = tools_by_server or {}
    probe_results = probe_results or {}
    all_problems = list(problems or [])
    configured_names = {server.name for server in scan.servers}
    for name in sorted(tools_by_server):
        if name not in configured_names:
            all_problems.append(
                f"Tools supplied for server '{name}', which is not in the "
                "configs scanned; it is not in the snapshot."
            )
    servers: list[dict] = []
    for index, server in enumerate(scan.servers):
        raw_tools, data_source, problem = _server_tools(
            index, server, tools_by_server, probe_results
        )
        if problem:
            all_problems.append(f"{server.client} / {server.name}: {problem}")
        if raw_tools is None:
            tools = None
            catalogue = None
            effective = None
            basis = None
        else:
            raw_tools = list({tool["name"]: tool for tool in raw_tools}.values())
            tools = sorted(
                (_tool_entry(tool) for tool in raw_tools),
                key=lambda entry: entry["name"],
            )
            catalogue_range = ZERO
            stubs = ZERO
            for tool in raw_tools:
                _chars, tokens = estimate_tool(tool)
                catalogue_range = catalogue_range + tokens
                stubs = stubs + stub_range(tool["name"])
            effective_range_value, basis = effective_range(
                server.client, catalogue_range, stubs
            )
            catalogue = catalogue_range.to_dict()
            effective = effective_range_value.to_dict()
        servers.append(
            {
                "client": server.client,
                "name": server.name,
                "scope": server.scope,
                "source": _safe_source(server.source),
                "transport": server.transport,
                "endpoint": server.endpoint,
                "disabled": bool(server.launch.disabled),
                "env_keys": sorted(server.env_keys),
                "header_keys": sorted(server.header_keys),
                "risk_flags": sorted(
                    (
                        {
                            key: value
                            for key, value in flag.to_dict().items()
                            if key != "message"
                        }
                        for flag in server.risk_flags
                    ),
                    key=lambda flag: (flag["code"], flag.get("key") or ""),
                ),
                "data_source": data_source,
                "tools": tools,
                "catalogue_tokens": catalogue,
                "effective_turn_zero_tokens": effective,
                "effective_basis": basis,
            }
        )
    servers.sort(
        key=lambda entry: (
            entry["client"],
            entry["name"].lower(),
            entry["name"],
            entry["scope"],
            entry["source"],
        )
    )
    known = sum(1 for entry in servers if entry["tools"] is not None)
    if not servers or known == 0:
        tool_data = "none"
    elif known == len(servers):
        tool_data = "full"
    else:
        tool_data = "partial"
    lockfile = {
        "schema_version": LOCKFILE_SCHEMA_VERSION,
        "kind": "toolledger_lockfile",
        "toolledger_version": __version__,
        "tool_data": tool_data,
        "servers": servers,
        "clients": client_totals(servers),
    }
    return lockfile, all_problems


def client_totals(servers: list[dict]) -> list[dict]:
    # Per-client totals; token totals are null unless every server is known.
    clients: dict[str, dict] = {}
    for entry in servers:
        bucket = clients.setdefault(
            entry["client"],
            {
                "client": entry["client"],
                "deferral_mode": deferral_for(entry["client"])[0],
                "servers": 0,
                "servers_with_tool_data": 0,
                "tool_count": 0,
                "catalogue_low": 0,
                "catalogue_high": 0,
                "effective_low": 0,
                "effective_high": 0,
            },
        )
        bucket["servers"] += 1
        if entry.get("tools") is not None:
            bucket["servers_with_tool_data"] += 1
            bucket["tool_count"] += len(entry["tools"])
            catalogue = entry.get("catalogue_tokens") or {"low": 0, "high": 0}
            effective = entry.get("effective_turn_zero_tokens") or {"low": 0, "high": 0}
            bucket["catalogue_low"] += catalogue["low"]
            bucket["catalogue_high"] += catalogue["high"]
            bucket["effective_low"] += effective["low"]
            bucket["effective_high"] += effective["high"]
    totals = []
    for client in sorted(clients):
        bucket = clients[client]
        complete = bucket["servers_with_tool_data"] == bucket["servers"]
        totals.append(
            {
                "client": client,
                "deferral_mode": bucket["deferral_mode"],
                "servers": bucket["servers"],
                "servers_with_tool_data": bucket["servers_with_tool_data"],
                "tool_count": bucket["tool_count"] if complete else None,
                "catalogue_tokens": (
                    {"low": bucket["catalogue_low"], "high": bucket["catalogue_high"]}
                    if complete
                    else None
                ),
                "effective_turn_zero_tokens": (
                    {"low": bucket["effective_low"], "high": bucket["effective_high"]}
                    if complete
                    else None
                ),
            }
        )
    return totals


def serialize_lockfile(lockfile: dict) -> bytes:
    text = json.dumps(lockfile, indent=2, sort_keys=True, ensure_ascii=False)
    return (text + "\n").encode("utf-8")


def write_lockfile(path: Path, lockfile: dict) -> str:
    # Atomic write; returns created, updated, or unchanged.
    payload = serialize_lockfile(lockfile)
    existed = path.is_file()
    if existed:
        try:
            if path.read_bytes() == payload:
                return "unchanged"
        except OSError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=path.name + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    return "updated" if existed else "created"


def _validate_server(entry: object, where: str) -> dict:
    if not isinstance(entry, dict):
        raise LockfileError(f"{where}: server entry is not an object.")
    for field in ("client", "name"):
        if not isinstance(entry.get(field), str) or not entry[field]:
            raise LockfileError(f"{where}: server entry has no {field}.")
    tools = entry.get("tools")
    if tools is not None:
        if not isinstance(tools, list):
            raise LockfileError(f"{where}: tools for {entry['name']} is not a list or null.")
        for tool in tools:
            if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
                raise LockfileError(
                    f"{where}: tool entry for {entry['name']} has no name."
                )
    for field in ("env_keys", "header_keys", "risk_flags"):
        if entry.get(field) is not None and not isinstance(entry[field], list):
            raise LockfileError(f"{where}: {field} for {entry['name']} is malformed.")
        entry[field] = entry.get(field) or []
    for field in ("scope", "source", "transport", "endpoint"):
        if not isinstance(entry.get(field), str):
            entry[field] = ""
    entry["disabled"] = bool(entry.get("disabled"))
    for field in ("catalogue_tokens", "effective_turn_zero_tokens"):
        value = entry.get(field)
        if value is not None and not (
            isinstance(value, dict)
            and isinstance(value.get("low"), int)
            and isinstance(value.get("high"), int)
        ):
            raise LockfileError(f"{where}: {field} for {entry['name']} is malformed.")
    return entry


def load_lockfile(path: Path) -> dict:
    where = path.name or str(path)
    if path.is_dir():
        raise LockfileError(f"{where}: path is a directory, not a lockfile.")
    if not path.is_file():
        raise LockfileError(
            f"{where}: lockfile does not exist. Run 'toolledger snapshot' to create one."
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise LockfileError(f"{where}: cannot read lockfile: {exc.strerror or exc}.")
    except (ValueError, UnicodeDecodeError):
        raise LockfileError(f"{where}: lockfile is not valid JSON.")
    if not isinstance(data, dict):
        raise LockfileError(f"{where}: lockfile top level is not an object.")
    version = data.get("schema_version")
    if version != LOCKFILE_SCHEMA_VERSION:
        raise LockfileError(
            f"{where}: unsupported lockfile schema_version {version!r}; "
            f"this toolledger reads version {LOCKFILE_SCHEMA_VERSION}."
        )
    servers = data.get("servers")
    if not isinstance(servers, list):
        raise LockfileError(f"{where}: lockfile has no servers list.")
    data["servers"] = [_validate_server(entry, where) for entry in servers]
    # Client totals are recomputed so a hand-edited lockfile cannot lie.
    data["clients"] = client_totals(data["servers"])
    return data
