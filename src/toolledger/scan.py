"""Scan orchestration: discover, parse, and assemble one result."""

from __future__ import annotations

from pathlib import Path

from .discovery import discover_configs, display_path, explicit_config
from .models import ScanResult
from .parsing import parse_config

CLIENT_ORDER = ["Claude Code", "Claude Desktop", "Cursor", "VS Code", "Codex", "Windsurf"]


def run_scan(
    home: Path,
    project_dir: Path,
    explicit_configs: list[Path] | None = None,
) -> ScanResult:
    # Explicit --config files replace discovery so targeted scans stay narrow.
    if explicit_configs:
        seen: set[str] = set()
        locations = []
        for path in explicit_configs:
            key = str(path.absolute())
            if key in seen:
                continue
            seen.add(key)
            locations.append(explicit_config(path))
    else:
        locations = discover_configs(home, project_dir)
    result = ScanResult()
    for location in locations:
        source = display_path(location.path, home, project_dir)
        servers, config_result = parse_config(location, source)
        result.servers.extend(servers)
        result.configs.append(config_result)
    result.servers.sort(
        key=lambda s: (
            CLIENT_ORDER.index(s.client) if s.client in CLIENT_ORDER else len(CLIENT_ORDER),
            s.client,
            s.name.lower(),
            s.source,
        )
    )
    return result
