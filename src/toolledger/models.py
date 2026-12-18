"""Data model for scan results. Records never hold secret values."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class RiskFlag:
    code: str
    severity: str
    message: str
    key: str | None = None
    secret_type: str | None = None
    length_class: str | None = None

    def to_dict(self) -> dict:
        data = {"code": self.code, "severity": self.severity, "message": self.message}
        if self.key is not None:
            data["key"] = self.key
        if self.secret_type is not None:
            data["secret_type"] = self.secret_type
        if self.length_class is not None:
            data["length_class"] = self.length_class
        return data


@dataclass
class LaunchSpec:
    # In-memory only launch details for opt-in probing; never serialized.
    command: str = ""
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    env_forward: list[str] = field(default_factory=list)
    cwd: str = ""
    disabled: bool = False


@dataclass
class ServerRecord:
    client: str
    name: str
    transport: str
    endpoint: str
    source: str
    scope: str = "user"
    env_keys: list[str] = field(default_factory=list)
    header_keys: list[str] = field(default_factory=list)
    risk_flags: list[RiskFlag] = field(default_factory=list)
    launch: LaunchSpec = field(default_factory=LaunchSpec, repr=False, compare=False)

    def to_dict(self) -> dict:
        return {
            "client": self.client,
            "name": self.name,
            "transport": self.transport,
            "endpoint": self.endpoint,
            "source": self.source,
            "scope": self.scope,
            "env_keys": list(self.env_keys),
            "header_keys": list(self.header_keys),
            "risk_flags": [flag.to_dict() for flag in self.risk_flags],
        }


@dataclass
class ConfigResult:
    client: str
    path: str
    status: str
    server_count: int = 0
    error: str | None = None

    def to_dict(self) -> dict:
        data = {
            "client": self.client,
            "path": self.path,
            "status": self.status,
            "server_count": self.server_count,
        }
        if self.error is not None:
            data["error"] = self.error
        return data


@dataclass
class ScanResult:
    servers: list[ServerRecord] = field(default_factory=list)
    configs: list[ConfigResult] = field(default_factory=list)

    @property
    def errors(self) -> list[ConfigResult]:
        return [c for c in self.configs if c.status in ("error", "skipped")]

    def summary(self) -> dict:
        flags = [flag for server in self.servers for flag in server.risk_flags]
        return {
            "servers": len(self.servers),
            "clients_with_servers": len({s.client for s in self.servers}),
            "config_files_checked": len(self.configs),
            "config_files_found": sum(1 for c in self.configs if c.status != "missing"),
            "config_errors": len(self.errors),
            "warnings": sum(1 for f in flags if f.severity == "warning"),
            "info_flags": sum(1 for f in flags if f.severity == "info"),
            "plaintext_secrets": sum(1 for f in flags if f.code == "plaintext_secret"),
        }

    def to_dict(self) -> dict:
        return {
            "schema_version": 1,
            "command": "scan",
            "summary": self.summary(),
            "servers": [server.to_dict() for server in self.servers],
            "configs": [config.to_dict() for config in self.configs],
        }
