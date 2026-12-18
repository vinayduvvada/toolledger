"""Evidence-based unused-server reporting from opted-in local transcripts.

Only MCP tool names and call counts are extracted. Transcript content,
prompts, and tool arguments are never stored or output.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from .cost import _price_tools
from .models import ScanResult

TOOL_NAME_RE = re.compile(r"^mcp__(.+)__(.+)$")


def normalize_server_name(name: str) -> str:
    # Clients sanitize server names in tool names; match on the same shape.
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


@dataclass
class Evidence:
    # Counts keyed by (normalized server name, tool name).
    counts: dict[tuple[str, str], int] = field(default_factory=dict)
    raw_server_names: dict[str, str] = field(default_factory=dict)
    files_scanned: int = 0
    files_skipped_by_window: int = 0
    malformed_lines: int = 0
    sources: list[str] = field(default_factory=list)
    covers_all_clients: bool = False
    covered_clients: list[str] = field(default_factory=list)
    days: int | None = None

    @property
    def total_calls(self) -> int:
        return sum(self.counts.values())

    def covers(self, client: str) -> bool:
        return self.covers_all_clients or client in self.covered_clients

    def coverage_dict(self) -> dict:
        return {
            "sources": list(self.sources),
            "files_scanned": self.files_scanned,
            "files_skipped_by_window": self.files_skipped_by_window,
            "malformed_lines_skipped": self.malformed_lines,
            "window_days": self.days,
            "covered_clients": "all" if self.covers_all_clients else list(self.covered_clients),
            "tool_calls_found": self.total_calls,
        }


def _extract_tool_names(node: object, found: list[str]) -> None:
    # Structured tool-use records only; free text mentioning a tool is not use.
    if isinstance(node, dict):
        node_type = node.get("type")
        name = node.get("name")
        if node_type in ("tool_use", "toolUse") and isinstance(name, str):
            found.append(name)
        for key in ("tool_name", "toolName"):
            value = node.get(key)
            if isinstance(value, str):
                found.append(value)
        for value in node.values():
            _extract_tool_names(value, found)
    elif isinstance(node, list):
        for item in node:
            _extract_tool_names(item, found)


def _scan_file(path: Path, evidence: Evidence) -> None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    evidence.files_scanned += 1
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            evidence.malformed_lines += 1
            continue
        names: list[str] = []
        _extract_tool_names(record, names)
        for name in names:
            match = TOOL_NAME_RE.match(name)
            if not match:
                continue
            server_part, tool_part = match.group(1), match.group(2)
            normalized = normalize_server_name(server_part)
            evidence.counts[(normalized, tool_part)] = (
                evidence.counts.get((normalized, tool_part), 0) + 1
            )
            evidence.raw_server_names.setdefault(normalized, server_part)


def collect_evidence(
    home: Path,
    include_transcripts: bool,
    evidence_dirs: list[Path],
    days: int | None = None,
    now: float | None = None,
) -> Evidence:
    evidence = Evidence(days=days)
    roots: list[tuple[Path, str]] = []
    if include_transcripts:
        roots.append((home / ".claude" / "projects", "Claude Code transcripts"))
        evidence.covered_clients.append("Claude Code")
    for directory in evidence_dirs:
        roots.append((directory, f"evidence dir {directory.name or directory}"))
        # Explicit dirs are vouched for by the user, so they cover all clients.
        evidence.covers_all_clients = True
    cutoff = None
    if days is not None:
        cutoff = (time.time() if now is None else now) - days * 86400
    for root, label in roots:
        evidence.sources.append(label)
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*.jsonl")):
            if cutoff is not None:
                try:
                    if path.stat().st_mtime < cutoff:
                        evidence.files_skipped_by_window += 1
                        continue
                except OSError:
                    continue
            _scan_file(path, evidence)
    return evidence


@dataclass
class UnusedResult:
    status: str
    servers: list[dict] = field(default_factory=list)
    evidence: Evidence | None = None
    problems: list[str] = field(default_factory=list)
    config_errors: int = 0
    unconfigured_evidence: list[dict] = field(default_factory=list)
    no_evidence_cost: dict | None = None

    def summary(self) -> dict:
        counts = {"used": 0, "no_evidence": 0, "no_coverage": 0, "cannot_judge": 0}
        for entry in self.servers:
            counts[entry["status"]] = counts.get(entry["status"], 0) + 1
        return {
            "servers": len(self.servers),
            **counts,
            "config_errors": self.config_errors,
            "problems": len(self.problems),
        }

    def to_dict(self) -> dict:
        return {
            "schema_version": 1,
            "command": "unused",
            "status": self.status,
            "note": (
                "Evidence-based, not proof. A server with no evidence of use "
                "may still be used in clients or windows the evidence does "
                "not cover."
            ),
            "summary": self.summary(),
            "evidence_coverage": (
                self.evidence.coverage_dict() if self.evidence else None
            ),
            "servers": self.servers,
            "unconfigured_servers_in_evidence": self.unconfigured_evidence,
            "no_evidence_catalogue_tokens": self.no_evidence_cost,
            "problems": list(self.problems),
        }


def build_unused(
    scan: ScanResult,
    evidence: Evidence | None,
    tools_by_server: dict[str, list[dict]] | None = None,
    problems: list[str] | None = None,
) -> UnusedResult:
    tools_by_server = tools_by_server or {}
    result = UnusedResult(
        status="ok",
        evidence=evidence,
        problems=list(problems or []),
        config_errors=len(scan.errors),
    )
    if evidence is None:
        result.status = "no_evidence_source"
    elif evidence.files_scanned == 0:
        result.status = "no_evidence_files"
        result.problems.append(
            "No transcript files were found in the evidence sources, so "
            "use cannot be judged."
        )

    configured_normalized = {
        normalize_server_name(server.name) for server in scan.servers
    }
    no_evidence_catalogue_low = 0
    no_evidence_catalogue_high = 0
    no_evidence_priced = 0
    no_evidence_unpriced = 0

    for server in scan.servers:
        entry = {
            "client": server.client,
            "name": server.name,
            "transport": server.transport,
            "source": server.source,
            "scope": server.scope,
            "status": "cannot_judge",
            "tool_calls": None,
            "distinct_tools": None,
            "tools_used": [],
        }
        if evidence is not None and evidence.files_scanned > 0:
            if not evidence.covers(server.client):
                entry["status"] = "no_coverage"
            else:
                normalized = normalize_server_name(server.name)
                per_tool = {
                    tool: count
                    for (srv, tool), count in evidence.counts.items()
                    if srv == normalized
                }
                entry["tool_calls"] = sum(per_tool.values())
                entry["distinct_tools"] = len(per_tool)
                entry["tools_used"] = [
                    {"name": tool, "calls": per_tool[tool]}
                    for tool in sorted(per_tool, key=lambda t: (-per_tool[t], t))
                ]
                entry["status"] = "used" if per_tool else "no_evidence"
        if entry["status"] == "no_evidence" and tools_by_server:
            tools = tools_by_server.get(server.name)
            if tools is not None:
                _priced, catalogue, _effective, _basis = _price_tools(server, tools)
                entry["catalogue_tokens"] = catalogue.to_dict()
                no_evidence_catalogue_low += catalogue.low
                no_evidence_catalogue_high += catalogue.high
                no_evidence_priced += 1
            else:
                entry["catalogue_tokens"] = None
                no_evidence_unpriced += 1
        result.servers.append(entry)

    if tools_by_server:
        result.no_evidence_cost = {
            "low": no_evidence_catalogue_low,
            "high": no_evidence_catalogue_high,
            "servers_priced": no_evidence_priced,
            "servers_without_tool_data": no_evidence_unpriced,
        }

    if evidence is not None:
        unconfigured: dict[str, dict] = {}
        for (normalized, tool), count in evidence.counts.items():
            if normalized in configured_normalized:
                continue
            bucket = unconfigured.setdefault(
                normalized,
                {
                    "server": evidence.raw_server_names.get(normalized, normalized),
                    "tool_calls": 0,
                    "distinct_tools": 0,
                },
            )
            bucket["tool_calls"] += count
            bucket["distinct_tools"] += 1
        result.unconfigured_evidence = sorted(
            unconfigured.values(), key=lambda item: -item["tool_calls"]
        )
    return result
