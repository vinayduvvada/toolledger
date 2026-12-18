"""Read-only discovery of MCP config files across clients."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ConfigLocation:
    client: str
    path: Path
    kind: str
    scope: str = "user"


def discover_configs(home: Path, project_dir: Path) -> list[ConfigLocation]:
    # Every known location is listed; missing files are reported as missing.
    candidates = [
        ConfigLocation("Claude Code", home / ".claude.json", "json"),
        ConfigLocation("Claude Code", project_dir / ".mcp.json", "json", "project"),
        ConfigLocation(
            "Claude Desktop",
            home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json",
            "json",
        ),
        ConfigLocation(
            "Claude Desktop",
            home / "AppData" / "Roaming" / "Claude" / "claude_desktop_config.json",
            "json",
        ),
        ConfigLocation(
            "Claude Desktop",
            home / ".config" / "Claude" / "claude_desktop_config.json",
            "json",
        ),
        ConfigLocation("Cursor", home / ".cursor" / "mcp.json", "json"),
        ConfigLocation("Cursor", project_dir / ".cursor" / "mcp.json", "json", "project"),
        ConfigLocation("VS Code", project_dir / ".vscode" / "mcp.json", "json", "project"),
        ConfigLocation(
            "VS Code",
            home / "Library" / "Application Support" / "Code" / "User" / "mcp.json",
            "json",
        ),
        ConfigLocation(
            "VS Code",
            home / "AppData" / "Roaming" / "Code" / "User" / "mcp.json",
            "json",
        ),
        ConfigLocation(
            "VS Code",
            home / ".config" / "Code" / "User" / "mcp.json",
            "json",
        ),
        ConfigLocation("Codex", home / ".codex" / "config.toml", "toml"),
        ConfigLocation(
            "Windsurf",
            home / ".codeium" / "windsurf" / "mcp_config.json",
            "json",
        ),
    ]
    seen: set[str] = set()
    locations: list[ConfigLocation] = []
    for location in candidates:
        key = str(location.path.absolute())
        if key in seen:
            continue
        seen.add(key)
        locations.append(location)
    return locations


def explicit_config(path: Path) -> ConfigLocation:
    # Infer the client label from the path so explicit files read naturally.
    parts = [part.lower() for part in path.parts]
    name = path.name.lower()
    kind = "toml" if path.suffix.lower() == ".toml" else "json"
    if name == "claude_desktop_config.json":
        client = "Claude Desktop"
    elif ".codex" in parts or name == "config.toml":
        client = "Codex"
    elif ".cursor" in parts:
        client = "Cursor"
    elif ".vscode" in parts or ("code" in parts and "user" in parts):
        client = "VS Code"
    elif "windsurf" in parts or name == "mcp_config.json":
        client = "Windsurf"
    elif name in (".claude.json", ".mcp.json"):
        client = "Claude Code"
    else:
        client = "Custom"
    return ConfigLocation(client, path, kind, "explicit")


def display_path(path: Path, home: Path, project_dir: Path) -> str:
    # Home-relative paths keep usernames out of shareable output.
    absolute = path.absolute()
    try:
        return "~/" + str(absolute.relative_to(home.absolute()))
    except ValueError:
        pass
    try:
        return str(absolute.relative_to(project_dir.absolute()))
    except ValueError:
        return str(path)
