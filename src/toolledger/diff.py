"""Drift detection between two snapshots.

Description and schema hash changes are the rug-pull and tool-poisoning
early warning: a tool you approved can quietly start telling the model
something different. Those changes, a changed endpoint host, and a new
plaintext secret are high severity. When either side lacks tool data
for a server, tool-level drift for that server cannot be judged and
the report says so instead of claiming no drift.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .lockfile import client_totals

SEVERITY_ORDER = {"high": 0, "warning": 1, "info": 2}


@dataclass
class DiffResult:
    changes: list[dict] = field(default_factory=list)
    cannot_judge: list[dict] = field(default_factory=list)
    cost_deltas: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    against: str = ""
    current: str = ""

    @property
    def has_drift(self) -> bool:
        return bool(self.changes)

    def summary(self) -> dict:
        counts = {"high": 0, "warning": 0, "info": 0}
        for change in self.changes:
            counts[change["severity"]] = counts.get(change["severity"], 0) + 1
        return {
            "changes": len(self.changes),
            "high": counts["high"],
            "warning": counts["warning"],
            "info": counts["info"],
            "servers_cannot_judge_tools": len(self.cannot_judge),
            "problems": len(self.problems),
        }

    def to_dict(self) -> dict:
        return {
            "schema_version": 1,
            "command": "diff",
            "against": self.against,
            "current": self.current,
            "drift_detected": self.has_drift,
            "summary": self.summary(),
            "changes": self.changes,
            "cannot_judge": self.cannot_judge,
            "cost_deltas": self.cost_deltas,
            "problems": list(self.problems),
        }


def _identity(entry: dict) -> tuple:
    return (
        entry.get("client", ""),
        entry.get("name", ""),
        entry.get("scope", "user"),
        entry.get("source", ""),
    )


def _match_servers(
    old_servers: list[dict], new_servers: list[dict]
) -> tuple[list[tuple[dict, dict]], list[dict], list[dict]]:
    # Exact identity first, then a unique client-and-name fallback.
    pairs: list[tuple[dict, dict]] = []
    old_left = list(old_servers)
    new_left = list(new_servers)
    for old in list(old_left):
        for new in list(new_left):
            if _identity(old) == _identity(new):
                pairs.append((old, new))
                old_left.remove(old)
                new_left.remove(new)
                break
    for old in list(old_left):
        candidates = [
            new
            for new in new_left
            if new.get("client") == old.get("client")
            and new.get("name") == old.get("name")
        ]
        rivals = [
            other
            for other in old_left
            if other.get("client") == old.get("client")
            and other.get("name") == old.get("name")
        ]
        if len(candidates) == 1 and len(rivals) == 1:
            pairs.append((old, candidates[0]))
            old_left.remove(old)
            new_left.remove(candidates[0])
    return pairs, old_left, new_left


def _change(
    result: DiffResult,
    change_type: str,
    severity: str,
    server: dict,
    detail: str,
    tool: str | None = None,
    old: object = None,
    new: object = None,
) -> None:
    entry = {
        "type": change_type,
        "severity": severity,
        "client": server.get("client", ""),
        "server": server.get("name", ""),
        "detail": detail,
    }
    if tool is not None:
        entry["tool"] = tool
    if old is not None:
        entry["old"] = old
    if new is not None:
        entry["new"] = new
    result.changes.append(entry)


def _flag_key(flag: dict) -> tuple:
    return (flag.get("code", ""), flag.get("key") or "")


def _diff_server_pair(result: DiffResult, old: dict, new: dict) -> None:
    if old.get("transport") != new.get("transport"):
        _change(
            result, "transport_changed", "warning", new,
            f"Transport changed from {old.get('transport')} to {new.get('transport')}.",
            old=old.get("transport"), new=new.get("transport"),
        )
    if old.get("endpoint") != new.get("endpoint"):
        _change(
            result, "endpoint_changed", "high", new,
            f"Command or host changed from {old.get('endpoint') or '(none)'} "
            f"to {new.get('endpoint') or '(none)'}.",
            old=old.get("endpoint"), new=new.get("endpoint"),
        )
    for field_name, label in (("env_keys", "Env"), ("header_keys", "Header")):
        old_keys = set(old.get(field_name) or [])
        new_keys = set(new.get(field_name) or [])
        added = sorted(new_keys - old_keys)
        removed = sorted(old_keys - new_keys)
        if added or removed:
            parts = []
            if added:
                parts.append(f"added {', '.join(added)}")
            if removed:
                parts.append(f"removed {', '.join(removed)}")
            _change(
                result, f"{field_name}_changed",
                "warning" if added else "info", new,
                f"{label} key names changed: {'; '.join(parts)}.",
                old=sorted(old_keys), new=sorted(new_keys),
            )
    old_flags = {_flag_key(flag): flag for flag in old.get("risk_flags") or []}
    new_flags = {_flag_key(flag): flag for flag in new.get("risk_flags") or []}
    for key in sorted(set(new_flags) - set(old_flags)):
        flag = new_flags[key]
        severity = "high" if flag.get("code") == "plaintext_secret" else (
            "warning" if flag.get("severity") == "warning" else "info"
        )
        detail = f"New risk flag {flag.get('code')}"
        if flag.get("key"):
            detail += f" on key {flag['key']}"
        _change(result, "risk_flag_appeared", severity, new, detail + ".")
    for key in sorted(set(old_flags) - set(new_flags)):
        flag = old_flags[key]
        detail = f"Risk flag {flag.get('code')} cleared"
        if flag.get("key"):
            detail += f" on key {flag['key']}"
        _change(result, "risk_flag_cleared", "info", new, detail + ".")
    if bool(old.get("disabled")) != bool(new.get("disabled")):
        now_disabled = bool(new.get("disabled"))
        _change(
            result, "disabled_changed",
            "info" if now_disabled else "warning", new,
            "Server was disabled." if now_disabled else "Server was re-enabled.",
            old=bool(old.get("disabled")), new=now_disabled,
        )
    old_tools = old.get("tools")
    new_tools = new.get("tools")
    if old_tools is None or new_tools is None:
        missing = []
        if old_tools is None:
            missing.append("lockfile")
        if new_tools is None:
            missing.append("current setup")
        result.cannot_judge.append(
            {
                "client": new.get("client", ""),
                "server": new.get("name", ""),
                "reason": (
                    "Tool-level drift cannot be judged: no tool data in the "
                    + " and ".join(missing)
                    + " for this server."
                ),
            }
        )
        return
    old_by_name = {tool["name"]: tool for tool in old_tools}
    new_by_name = {tool["name"]: tool for tool in new_tools}
    for name in sorted(set(new_by_name) - set(old_by_name)):
        _change(
            result, "tool_added", "warning", new,
            f"New tool {name} appeared.", tool=name,
        )
    for name in sorted(set(old_by_name) - set(new_by_name)):
        _change(
            result, "tool_removed", "info", new,
            f"Tool {name} was removed.", tool=name,
        )
    for name in sorted(set(old_by_name) & set(new_by_name)):
        before = old_by_name[name]
        after = new_by_name[name]
        if before.get("description_sha256") != after.get("description_sha256"):
            _change(
                result, "tool_description_changed", "high", new,
                f"Description of tool {name} changed. Review what it now "
                "tells the model before trusting it.",
                tool=name,
            )
        if before.get("input_schema_sha256") != after.get("input_schema_sha256"):
            _change(
                result, "tool_schema_changed", "high", new,
                f"Input schema of tool {name} changed.",
                tool=name,
            )


def _cost_deltas(old: dict, new: dict) -> list[dict]:
    old_clients = {
        entry["client"]: entry
        for entry in (old.get("clients") or client_totals(old.get("servers") or []))
    }
    new_clients = {
        entry["client"]: entry
        for entry in (new.get("clients") or client_totals(new.get("servers") or []))
    }
    deltas = []
    for client in sorted(set(old_clients) | set(new_clients)):
        before = old_clients.get(client)
        after = new_clients.get(client)
        entry: dict = {"client": client}
        for field_name, label in (
            ("catalogue_tokens", "catalogue"),
            ("effective_turn_zero_tokens", "effective_turn_zero"),
        ):
            old_value = before.get(field_name) if before else None
            new_value = after.get(field_name) if after else None
            if old_value is None or new_value is None:
                entry[label] = None
            else:
                entry[label] = {
                    "old": old_value,
                    "new": new_value,
                    "delta": {
                        "low": new_value["low"] - old_value["low"],
                        "high": new_value["high"] - old_value["high"],
                    },
                }
        deltas.append(entry)
    return deltas


def compute_diff(
    old: dict,
    new: dict,
    problems: list[str] | None = None,
    against: str = "",
    current: str = "",
) -> DiffResult:
    result = DiffResult(
        problems=list(problems or []), against=against, current=current
    )
    pairs, removed, added = _match_servers(
        old.get("servers") or [], new.get("servers") or []
    )
    for entry in added:
        _change(
            result, "server_added", "warning", entry,
            f"Server {entry.get('name')} was added to {entry.get('client')}.",
        )
    for entry in removed:
        _change(
            result, "server_removed", "info", entry,
            f"Server {entry.get('name')} was removed from {entry.get('client')}.",
        )
    for old_entry, new_entry in pairs:
        _diff_server_pair(result, old_entry, new_entry)
    result.changes.sort(
        key=lambda change: (
            SEVERITY_ORDER.get(change["severity"], 3),
            change["client"],
            change["server"].lower(),
            change.get("tool") or "",
            change["type"],
        )
    )
    result.cannot_judge.sort(key=lambda item: (item["client"], item["server"].lower()))
    result.cost_deltas = _cost_deltas(old, new)
    return result
