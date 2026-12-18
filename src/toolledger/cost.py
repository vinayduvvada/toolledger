"""Cost report assembly: catalogue and effective turn-zero cost per client."""

from __future__ import annotations

from dataclasses import dataclass, field

from .models import ScanResult, ServerRecord
from .probe import ProbeResult
from .tokens import (
    ZERO,
    TokenRange,
    deferral_for,
    effective_range,
    estimate_tool,
    method_dict,
    stub_range,
)


@dataclass
class ServerCost:
    server: ServerRecord
    data_source: str
    tools: list[dict] = field(default_factory=list)
    catalogue: TokenRange | None = None
    effective: TokenRange | None = None
    effective_basis: str | None = None
    probe_status: str | None = None
    problem: str | None = None

    @property
    def known(self) -> bool:
        return self.catalogue is not None

    def to_dict(self) -> dict:
        data = {
            "client": self.server.client,
            "name": self.server.name,
            "transport": self.server.transport,
            "source": self.server.source,
            "scope": self.server.scope,
            "data_source": self.data_source,
            "tool_count": len(self.tools) if self.known else None,
            "catalogue_tokens": self.catalogue.to_dict() if self.catalogue else None,
            "effective_turn_zero_tokens": (
                self.effective.to_dict() if self.effective else None
            ),
            "effective_basis": self.effective_basis,
            "tools": self.tools,
        }
        if self.probe_status is not None:
            data["probe_status"] = self.probe_status
        if self.problem is not None:
            data["problem"] = self.problem
        return data


@dataclass
class CostResult:
    servers: list[ServerCost] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    config_errors: int = 0
    has_data_source: bool = False

    @property
    def known_servers(self) -> list[ServerCost]:
        return [entry for entry in self.servers if entry.known]

    def client_totals(self) -> list[dict]:
        clients: dict[str, dict] = {}
        for entry in self.servers:
            bucket = clients.setdefault(
                entry.server.client,
                {
                    "client": entry.server.client,
                    "deferral_mode": deferral_for(entry.server.client)[0],
                    "servers": 0,
                    "servers_with_known_cost": 0,
                    "servers_with_unknown_cost": 0,
                    "tool_count": 0,
                    "catalogue": ZERO,
                    "effective": ZERO,
                },
            )
            bucket["servers"] += 1
            if entry.known:
                bucket["servers_with_known_cost"] += 1
                bucket["tool_count"] += len(entry.tools)
                bucket["catalogue"] = bucket["catalogue"] + entry.catalogue
                bucket["effective"] = bucket["effective"] + entry.effective
            else:
                bucket["servers_with_unknown_cost"] += 1
        totals = []
        for bucket in clients.values():
            known = bucket["servers_with_known_cost"] > 0
            totals.append(
                {
                    "client": bucket["client"],
                    "deferral_mode": bucket["deferral_mode"],
                    "servers": bucket["servers"],
                    "servers_with_known_cost": bucket["servers_with_known_cost"],
                    "servers_with_unknown_cost": bucket["servers_with_unknown_cost"],
                    "tool_count": bucket["tool_count"] if known else None,
                    "catalogue_tokens": bucket["catalogue"].to_dict() if known else None,
                    "effective_turn_zero_tokens": (
                        bucket["effective"].to_dict() if known else None
                    ),
                }
            )
        return totals

    def summary(self) -> dict:
        known = self.known_servers
        catalogue = ZERO
        effective = ZERO
        for entry in known:
            catalogue = catalogue + entry.catalogue
            effective = effective + entry.effective
        return {
            "servers": len(self.servers),
            "servers_with_known_cost": len(known),
            "servers_with_unknown_cost": len(self.servers) - len(known),
            "known_tool_count": sum(len(entry.tools) for entry in known),
            "catalogue_tokens": catalogue.to_dict() if known else None,
            "effective_turn_zero_tokens": effective.to_dict() if known else None,
            "config_errors": self.config_errors,
            "problems": len(self.problems),
        }

    def top_tools(self, limit: int = 10) -> list[dict]:
        ranked = []
        for entry in self.known_servers:
            for tool in entry.tools:
                ranked.append(
                    {
                        "client": entry.server.client,
                        "server": entry.server.name,
                        "name": tool["name"],
                        "tokens": tool["tokens"],
                    }
                )
        ranked.sort(key=lambda item: (-item["tokens"]["high"], item["name"]))
        return ranked[:limit]

    def to_dict(self) -> dict:
        return {
            "schema_version": 1,
            "command": "cost",
            "method": method_dict(),
            "summary": self.summary(),
            "clients": self.client_totals(),
            "servers": [entry.to_dict() for entry in self.servers],
            "top_tools": self.top_tools(),
            "problems": list(self.problems),
        }


def _price_tools(server: ServerRecord, tools: list[dict]) -> ServerCost:
    priced = []
    catalogue = ZERO
    stubs = ZERO
    for tool in tools:
        chars, tokens = estimate_tool(tool)
        catalogue = catalogue + tokens
        stubs = stubs + stub_range(tool["name"])
        priced.append({"name": tool["name"], "chars": chars, "tokens": tokens.to_dict()})
    priced.sort(key=lambda item: (-item["tokens"]["high"], item["name"]))
    effective, basis = effective_range(server.client, catalogue, stubs)
    return priced, catalogue, effective, basis


def build_cost(
    scan: ScanResult,
    tools_by_server: dict[str, list[dict]],
    probe_results: dict[int, ProbeResult] | None = None,
    problems: list[str] | None = None,
    has_data_source: bool = False,
) -> CostResult:
    # Probe results are keyed by index into scan.servers.
    probe_results = probe_results or {}
    result = CostResult(
        problems=list(problems or []),
        config_errors=len(scan.errors),
        has_data_source=has_data_source,
    )
    configured_names = {server.name for server in scan.servers}
    for name in sorted(tools_by_server):
        if name not in configured_names:
            result.problems.append(
                f"Tools supplied for server '{name}', which is not in the "
                "configs scanned; its cost is not included."
            )
    for index, server in enumerate(scan.servers):
        probe = probe_results.get(index)
        if probe is not None and probe.status == "ok":
            priced, catalogue, effective, basis = _price_tools(server, probe.tools)
            result.servers.append(
                ServerCost(
                    server=server,
                    data_source="probe",
                    tools=priced,
                    catalogue=catalogue,
                    effective=effective,
                    effective_basis=basis,
                    probe_status="ok",
                )
            )
        elif server.name in tools_by_server:
            priced, catalogue, effective, basis = _price_tools(
                server, tools_by_server[server.name]
            )
            entry = ServerCost(
                server=server,
                data_source="tools_file",
                tools=priced,
                catalogue=catalogue,
                effective=effective,
                effective_basis=basis,
            )
            if probe is not None:
                entry.probe_status = probe.status
                if probe.is_problem:
                    entry.problem = probe.error
            result.servers.append(entry)
        else:
            entry = ServerCost(server=server, data_source="unknown")
            if probe is not None:
                entry.probe_status = probe.status
                entry.data_source = "probe" if probe.status != "declined" else "unknown"
                if probe.error:
                    entry.problem = probe.error
            result.servers.append(entry)
    # Known costs first, most expensive first; unknowns keep scan order.
    result.servers.sort(
        key=lambda entry: (
            0 if entry.known else 1,
            -(entry.catalogue.high if entry.catalogue else 0),
            entry.server.client,
            entry.server.name.lower(),
        )
    )
    return result
