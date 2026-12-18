"""Parsing of MCP config files into secret-free server records."""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 has no tomllib in the stdlib.
    tomllib = None

from .discovery import ConfigLocation
from .models import ConfigResult, LaunchSpec, RiskFlag, ServerRecord
from .secrets import classify_secret, length_class

SHELL_COMMANDS = {"sh", "bash", "zsh", "fish", "cmd", "powershell", "pwsh"}
AUTO_INSTALL_RUNNERS = {"uvx", "bunx"}
SENSITIVE_QUERY_KEYS = re.compile(
    r"(api[_-]?key|token|secret|password|auth|credential)", re.IGNORECASE
)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}


def _command_basename(command: str) -> str:
    name = command.replace("\\", "/").rstrip("/").split("/")[-1]
    for suffix in (".exe", ".cmd", ".bat", ".ps1"):
        if name.lower().endswith(suffix):
            name = name[: -len(suffix)]
            break
    return name


def _split_command(command: str, args: list[str]) -> tuple[str, list[str]]:
    # Some configs put the whole invocation in the command string.
    text = command.strip()
    if " " not in text and "\t" not in text:
        return text, args
    if re.match(r"^[A-Za-z]:\\", text) and not re.search(r"\s[-/]", text):
        return text, args
    try:
        parts = shlex.split(text)
    except ValueError:
        return text, args
    if len(parts) < 2:
        return text, args
    return parts[0], parts[1:] + args


def _secret_flags(
    values: dict, where: str, source: str
) -> list[RiskFlag]:
    flags: list[RiskFlag] = []
    for key in sorted(values, key=str):
        found = classify_secret(str(key), values[key])
        if found is None:
            continue
        secret_type, size = found
        flags.append(
            RiskFlag(
                code="plaintext_secret",
                severity="warning",
                message=(
                    f"Plaintext {secret_type} in {where} {key} "
                    f"({size} value) in {source}; move it to an environment "
                    "reference or secret store."
                ),
                key=str(key),
                secret_type=secret_type,
                length_class=size,
            )
        )
    return flags


def _url_flags(url: str, source: str) -> tuple[str, str, list[RiskFlag]]:
    # Returns (host endpoint, scheme, flags). Credentials are never returned.
    parsed = urlparse(url)
    host = parsed.hostname or ""
    endpoint = host
    try:
        if parsed.port:
            endpoint = f"{host}:{parsed.port}"
    except ValueError:
        endpoint = host
    flags: list[RiskFlag] = []
    credential_values: list[tuple[str, str]] = []
    if parsed.password:
        credential_values.append(("url password", parsed.password))
    elif parsed.username:
        credential_values.append(("url username", parsed.username))
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        if value and SENSITIVE_QUERY_KEYS.search(key):
            credential_values.append((key, value))
    for key, value in credential_values:
        flags.append(
            RiskFlag(
                code="plaintext_secret",
                severity="warning",
                message=(
                    f"Plaintext credential in URL {key} "
                    f"({length_class(value)} value) in {source}; "
                    "URLs get logged and shared, move it to a header reference."
                ),
                key=key,
                secret_type="credential",
                length_class=length_class(value),
            )
        )
    if parsed.scheme.lower() == "http" and host.lower() not in LOCAL_HOSTS:
        flags.append(
            RiskFlag(
                code="non_https_remote",
                severity="warning",
                message=f"Remote server over plain HTTP ({host}); traffic is not encrypted.",
            )
        )
    return endpoint, parsed.scheme.lower(), flags


def _command_flags(basename: str, args: list[str]) -> list[RiskFlag]:
    flags: list[RiskFlag] = []
    lowered = basename.lower()
    if lowered in SHELL_COMMANDS and any(
        arg in ("-c", "/c", "-command") for arg in args
    ):
        flags.append(
            RiskFlag(
                code="shell_wrapped_command",
                severity="warning",
                message=(
                    f"Server launches through a shell ({lowered}); "
                    "review the wrapped command before trusting it."
                ),
            )
        )
    auto_install = lowered in AUTO_INSTALL_RUNNERS or (
        lowered == "npx" and any(arg in ("-y", "--yes") for arg in args)
    ) or (
        lowered in ("pipx", "pnpm", "yarn") and args[:1] in (["run"], ["dlx"])
    )
    if auto_install:
        flags.append(
            RiskFlag(
                code="auto_install_runner",
                severity="info",
                message=(
                    f"Server is fetched and run by {lowered} at launch; "
                    "pin a version so the code cannot change silently."
                ),
            )
        )
    return flags


def _infer_transport(raw: dict, has_command: bool, url: str) -> str:
    declared = str(raw.get("type") or raw.get("transport") or "").lower()
    if declared in ("http", "streamable-http", "streamable_http"):
        return "http"
    if declared == "sse":
        return "sse"
    if declared == "stdio":
        return "stdio"
    if url:
        return "sse" if urlparse(url).path.rstrip("/").endswith("/sse") else "http"
    if has_command:
        return "stdio"
    return "unknown"


def build_server(
    client: str, name: str, raw: object, source: str, scope: str
) -> ServerRecord:
    if not isinstance(raw, dict):
        return ServerRecord(
            client=client,
            name=name,
            transport="unknown",
            endpoint="",
            source=source,
            scope=scope,
            risk_flags=[
                RiskFlag(
                    code="invalid_server_config",
                    severity="warning",
                    message="Server entry is not an object; the client will likely ignore it.",
                )
            ],
        )
    env = raw.get("env") if isinstance(raw.get("env"), dict) else {}
    headers = {}
    for header_key in ("headers", "http_headers", "httpHeaders"):
        if isinstance(raw.get(header_key), dict):
            headers = raw[header_key]
            break
    env_keys = sorted(str(key) for key in env)
    env_forward: list[str] = []
    # Codex can name env vars to forward without storing values.
    for key in ("env_vars", "bearer_token_env_var"):
        value = raw.get(key)
        if isinstance(value, list):
            env_keys.extend(str(item) for item in value)
            env_forward.extend(str(item) for item in value)
        elif isinstance(value, str) and value:
            env_keys.append(value)
            env_forward.append(value)
    env_keys = sorted(set(env_keys))

    raw_args = raw.get("args") if isinstance(raw.get("args"), list) else []
    args = [str(arg) for arg in raw_args]
    command = raw.get("command")
    command = command if isinstance(command, str) else ""
    url = ""
    for url_key in ("url", "serverUrl", "httpUrl", "endpoint"):
        if isinstance(raw.get(url_key), str) and raw[url_key]:
            url = raw[url_key]
            break

    flags: list[RiskFlag] = []
    if raw.get("enabled") is False or raw.get("disabled") is True:
        flags.append(
            RiskFlag(
                code="disabled",
                severity="info",
                message="Server is disabled in this config; it still counts as configured surface.",
            )
        )
    flags.extend(_secret_flags(env, "env var", source))
    flags.extend(_secret_flags(headers, "header", source))

    endpoint = ""
    if url:
        endpoint, _scheme, url_flags = _url_flags(url, source)
        flags.extend(url_flags)
    basename = ""
    split_command, split_args = command, args
    if command:
        split_command, split_args = _split_command(command, args)
        basename = _command_basename(split_command)
        flags.extend(_command_flags(basename, split_args))
        if not endpoint:
            endpoint = basename
    if not command and not url:
        flags.append(
            RiskFlag(
                code="missing_command_or_url",
                severity="warning",
                message="Server has neither a command nor a URL; it cannot start as configured.",
            )
        )

    return ServerRecord(
        client=client,
        name=name,
        transport=_infer_transport(raw, bool(command), url),
        endpoint=endpoint,
        source=source,
        scope=scope,
        env_keys=env_keys,
        header_keys=sorted(str(key) for key in headers),
        risk_flags=flags,
        launch=LaunchSpec(
            command=split_command,
            args=list(split_args),
            env={str(k): str(v) for k, v in env.items() if v is not None},
            env_forward=sorted(set(env_forward)),
            cwd=raw.get("cwd") if isinstance(raw.get("cwd"), str) else "",
            disabled=raw.get("enabled") is False or raw.get("disabled") is True,
        ),
    )


def _servers_from_json(data: dict, location: ConfigLocation, source: str):
    servers: list[ServerRecord] = []
    maps: list[tuple[str, dict]] = []
    for key in ("mcpServers", "servers"):
        if key in data:
            if not isinstance(data[key], dict):
                raise ValueError(f'"{key}" is not an object')
            maps.append((location.scope, data[key]))
    projects = data.get("projects")
    if isinstance(projects, dict):
        for project_path, project in projects.items():
            if isinstance(project, dict) and isinstance(project.get("mcpServers"), dict):
                label = Path(str(project_path)).name or "project"
                maps.append((f"project:{label}", project["mcpServers"]))
    for scope, server_map in maps:
        for name in sorted(server_map, key=str):
            servers.append(
                build_server(location.client, str(name), server_map[name], source, scope)
            )
    return servers


def _servers_from_toml(data: dict, location: ConfigLocation, source: str):
    server_map = data.get("mcp_servers")
    if server_map is None:
        return []
    if not isinstance(server_map, dict):
        raise ValueError('"mcp_servers" is not a table')
    return [
        build_server(location.client, str(name), server_map[name], source, location.scope)
        for name in sorted(server_map, key=str)
    ]


def parse_config(
    location: ConfigLocation, source: str
) -> tuple[list[ServerRecord], ConfigResult]:
    # One bad file never stops the scan; it becomes an error record.
    path = location.path
    if path.is_dir():
        return [], ConfigResult(
            location.client, source, "error", error="Path is a directory, not a config file."
        )
    if not path.is_file():
        if location.scope == "explicit":
            return [], ConfigResult(
                location.client, source, "error", error="File does not exist."
            )
        return [], ConfigResult(location.client, source, "missing")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return [], ConfigResult(location.client, source, "error", error=f"Cannot read file: {exc.strerror or exc}")
    except UnicodeDecodeError:
        return [], ConfigResult(location.client, source, "error", error="File is not valid UTF-8 text.")
    try:
        if location.kind == "toml":
            if tomllib is None:
                return [], ConfigResult(
                    location.client,
                    source,
                    "skipped",
                    error="TOML parsing needs Python 3.11 or later; this config was skipped.",
                )
            data = tomllib.loads(text)
            servers = _servers_from_toml(data, location, source)
        else:
            data = json.loads(text)
            if not isinstance(data, dict):
                raise ValueError("top level is not a JSON object")
            servers = _servers_from_json(data, location, source)
    except (ValueError, TypeError) as exc:
        kind = "TOML" if location.kind == "toml" else "JSON"
        # Parser messages carry positions, not file content, so they are safe.
        return [], ConfigResult(
            location.client, source, "error", error=f"Invalid {kind}: {exc}"
        )
    return servers, ConfigResult(location.client, source, "ok", server_count=len(servers))
