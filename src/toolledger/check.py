"""CI gates over the current setup and the lockfile.

Gates fail closed: a gate that cannot be evaluated (a cost limit with
unknown cost, growth with no lockfile tool data, drift with no tool
data on one side) fails with an explicit reason, unless --allow-unknown
is passed, in which case it is reported as skipped. A gate that
silently passes on missing data would be worse than no gate.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

from .diff import compute_diff
from .lockfile import load_lockfile

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 has no tomllib in the stdlib.
    tomllib = None  # type: ignore[assignment]

CONFIG_FILE_NAME = "toolledger.toml"

_INT_KEYS = ("max_effective_tokens", "max_catalogue_tokens")
_FLOAT_KEYS = ("max_growth_percent",)
_BOOL_KEYS = ("fail_on_drift", "fail_on_plaintext_secrets", "allow_unknown")
_STR_KEYS = ("lockfile",)
KNOWN_KEYS = _INT_KEYS + _FLOAT_KEYS + _BOOL_KEYS + _STR_KEYS
GATE_KEYS = (
    "max_effective_tokens",
    "max_catalogue_tokens",
    "max_growth_percent",
    "fail_on_drift",
    "fail_on_plaintext_secrets",
)


class CheckConfigError(Exception):
    # A check config file problem, with a user-facing message.
    pass


@dataclass
class CheckSettings:
    max_effective_tokens: int | None = None
    max_catalogue_tokens: int | None = None
    max_growth_percent: float | None = None
    fail_on_drift: bool | None = None
    fail_on_plaintext_secrets: bool | None = None
    allow_unknown: bool = False
    lockfile: str | None = None
    config_file: str | None = None

    def gates_specified(self) -> bool:
        # An explicit false still counts as the user specifying gates.
        return any(getattr(self, key) is not None for key in GATE_KEYS)


@dataclass
class CheckResult:
    gates: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    lockfile: str = ""
    config_file: str | None = None
    allow_unknown: bool = False

    @property
    def failed(self) -> bool:
        return any(gate["status"] == "fail" for gate in self.gates)

    def summary(self) -> dict:
        counts = {"pass": 0, "fail": 0, "skipped": 0}
        for gate in self.gates:
            counts[gate["status"]] = counts.get(gate["status"], 0) + 1
        return {**counts, "problems": len(self.problems)}

    def to_dict(self) -> dict:
        return {
            "schema_version": 1,
            "command": "check",
            "lockfile": self.lockfile,
            "config_file": self.config_file,
            "allow_unknown": self.allow_unknown,
            "passed": not self.failed and not self.problems,
            "summary": self.summary(),
            "gates": self.gates,
            "problems": list(self.problems),
        }


def load_check_config(path: Path) -> dict:
    # Reads the [check] table; raises CheckConfigError on any problem.
    if tomllib is None:
        raise CheckConfigError(
            f"{path.name}: check config files need Python 3.11 or later "
            f"(this is Python {sys.version_info.major}.{sys.version_info.minor}); "
            "command-line flags still work."
        )
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise CheckConfigError(
            f"{path.name}: cannot read config file: {exc.strerror or exc}."
        )
    except Exception:
        raise CheckConfigError(f"{path.name}: config file is not valid TOML.")
    table = data.get("check", {})
    if not isinstance(table, dict):
        raise CheckConfigError(f"{path.name}: [check] must be a table.")
    values: dict = {}
    for key, value in table.items():
        if key not in KNOWN_KEYS:
            raise CheckConfigError(
                f"{path.name}: unknown [check] key '{key}'. "
                f"Known keys: {', '.join(KNOWN_KEYS)}."
            )
        if key in _INT_KEYS:
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise CheckConfigError(
                    f"{path.name}: {key} must be a non-negative integer."
                )
        elif key in _FLOAT_KEYS:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise CheckConfigError(
                    f"{path.name}: {key} must be a non-negative number."
                )
            value = float(value)
        elif key in _BOOL_KEYS:
            if not isinstance(value, bool):
                raise CheckConfigError(f"{path.name}: {key} must be true or false.")
        elif key in _STR_KEYS:
            if not isinstance(value, str) or not value:
                raise CheckConfigError(f"{path.name}: {key} must be a path string.")
        values[key] = value
    return values


def _gate(
    result: CheckResult, name: str, status: str, reason: str, details=None
) -> None:
    gate = {"name": name, "status": status, "reason": reason}
    if details is not None:
        gate["details"] = details
    result.gates.append(gate)


def _unknown_gate(
    result: CheckResult, name: str, reason: str, allow_unknown: bool, details=None
) -> None:
    if allow_unknown:
        _gate(result, name, "skipped", reason + " Skipped by --allow-unknown.", details)
    else:
        _gate(
            result, name, "fail",
            reason + " Failing closed; pass --allow-unknown to skip instead.",
            details,
        )



def _client_sums(snapshot: dict) -> dict[str, dict]:
    # Partial sums are kept: a known subtotal over a limit already fails.
    clients: dict[str, dict] = {}
    for entry in snapshot.get("servers") or []:
        bucket = clients.setdefault(
            entry["client"],
            {"client": entry["client"], "servers": 0, "servers_with_tool_data": 0,
             "catalogue_tokens": None, "effective_turn_zero_tokens": None},
        )
        bucket["servers"] += 1
        if entry.get("tools") is not None:
            bucket["servers_with_tool_data"] += 1
            for field_name in ("catalogue_tokens", "effective_turn_zero_tokens"):
                value = entry.get(field_name) or {"low": 0, "high": 0}
                total = bucket[field_name] or {"low": 0, "high": 0}
                bucket[field_name] = {
                    "low": total["low"] + value["low"],
                    "high": total["high"] + value["high"],
                }
    return clients

def _cost_limit_gate(
    result: CheckResult,
    name: str,
    field_name: str,
    limit: int,
    current: dict,
    allow_unknown: bool,
) -> None:
    totals = list(_client_sums(current).values())
    details = []
    over: list[str] = []
    unknown: list[str] = []
    for entry in totals:
        value = entry.get(field_name)
        complete = (
            entry.get("servers_with_tool_data", 0) == entry.get("servers", 0)
        )
        details.append(
            {"client": entry["client"], "tokens": value, "limit": limit,
             "complete": complete}
        )
        if value is not None and value["high"] > limit:
            over.append(
                f"{entry['client']} high estimate {value['high']:,} over limit {limit:,}"
            )
        elif not complete:
            unknown.append(entry["client"])
    label = "Effective turn-zero" if "effective" in field_name else "Catalogue"
    if over:
        _gate(result, name, "fail", f"{label} cost over the limit: " + "; ".join(over) + ".", details)
    elif unknown:
        _unknown_gate(
            result, name,
            f"{label} cost is unknown for {', '.join(unknown)} "
            "(no tool data for every server), so the limit cannot be verified. "
            "Supply --tools-file or --probe.",
            allow_unknown, details,
        )
    elif not totals:
        _gate(result, name, "pass", f"No servers configured; {label.lower()} cost is zero.", details)
    else:
        _gate(result, name, "pass", f"{label} cost within the limit of {limit:,} tokens per client.", details)


def _growth_gate(
    result: CheckResult,
    percent: float,
    current: dict,
    lockfile: dict | None,
    lockfile_name: str,
    allow_unknown: bool,
) -> None:
    name = "max_growth_percent"
    if lockfile is None:
        _unknown_gate(
            result, name,
            f"No lockfile at {lockfile_name}, so catalogue growth cannot be measured. "
            "Run 'toolledger snapshot' first.",
            allow_unknown,
        )
        return
    old_totals = _client_sums(lockfile)
    new_totals = _client_sums(current)
    details = []
    over: list[str] = []
    unknown: list[str] = []
    for client in sorted(set(old_totals) | set(new_totals)):
        before = old_totals.get(client)
        after = new_totals.get(client)
        old_value = before.get("catalogue_tokens") if before else None
        new_value = after.get("catalogue_tokens") if after else None
        old_complete = bool(before) and (
            before.get("servers_with_tool_data", 0) == before.get("servers", 0)
        )
        new_complete = bool(after) and (
            after.get("servers_with_tool_data", 0) == after.get("servers", 0)
        )
        growth = None
        if before is None and new_value is not None and new_complete:
            growth = float("inf") if new_value["high"] > 0 else 0.0
        elif old_value is not None and new_value is not None and old_complete and new_complete:
            if old_value["high"] > 0:
                growth = (new_value["high"] - old_value["high"]) / old_value["high"] * 100
            elif new_value["high"] > 0:
                growth = float("inf")
            else:
                growth = 0.0
        details.append(
            {
                "client": client,
                "old_catalogue_tokens": old_value,
                "new_catalogue_tokens": new_value,
                "growth_percent": (
                    None if growth is None or growth == float("inf")
                    else round(growth, 2)
                ),
                "limit_percent": percent,
            }
        )
        if growth is None:
            # A client that vanished entirely is drift, not growth.
            if after is None and old_complete:
                continue
            unknown.append(client)
        elif growth == float("inf"):
            over.append(f"{client} has catalogue cost with no lockfile baseline")
        elif growth > percent:
            over.append(f"{client} grew {growth:.1f}% (limit {percent:g}%)")
    if over:
        _gate(result, name, "fail", "Catalogue cost growth over the limit: " + "; ".join(over) + ".", details)
    elif unknown:
        _unknown_gate(
            result, name,
            f"Catalogue growth cannot be measured for {', '.join(unknown)} "
            "(tool data missing on one side). Snapshot and check with the "
            "same --tools-file or --probe source.",
            allow_unknown, details,
        )
    else:
        _gate(result, name, "pass", f"Catalogue growth within {percent:g}% per client versus the lockfile.", details)


def run_check(
    settings: CheckSettings,
    current: dict,
    lockfile_path: Path,
    problems: list[str] | None = None,
) -> CheckResult:
    # Raises LockfileError when a present lockfile is malformed.
    result = CheckResult(
        problems=list(problems or []),
        lockfile=lockfile_path.name or str(lockfile_path),
        config_file=settings.config_file,
        allow_unknown=settings.allow_unknown,
    )
    specified = settings.gates_specified()
    run_plaintext = bool(settings.fail_on_plaintext_secrets)
    run_drift = bool(settings.fail_on_drift)
    if not specified:
        run_plaintext = True
        run_drift = True
    elif not (
        run_plaintext or run_drift
        or settings.max_effective_tokens is not None
        or settings.max_catalogue_tokens is not None
        or settings.max_growth_percent is not None
    ):
        # Only explicit disables were given; run the other default gate
        # rather than silently passing with zero gates evaluated.
        run_plaintext = settings.fail_on_plaintext_secrets is None
        run_drift = settings.fail_on_drift is None
    lockfile = None
    if (run_drift or settings.max_growth_percent is not None) and lockfile_path.is_file():
        lockfile = load_lockfile(lockfile_path)

    if run_plaintext:
        offenders = [
            f"{entry['client']} / {entry['name']}"
            + (f" key {flag['key']}" if flag.get("key") else "")
            for entry in current.get("servers") or []
            for flag in entry.get("risk_flags") or []
            if flag.get("code") == "plaintext_secret"
        ]
        if offenders:
            _gate(
                result, "fail_on_plaintext_secrets", "fail",
                f"{len(offenders)} plaintext secret(s) in config files: "
                + "; ".join(offenders)
                + ". Values are never printed; move them to environment references.",
            )
        else:
            _gate(result, "fail_on_plaintext_secrets", "pass", "No plaintext secrets flagged.")

    if settings.max_effective_tokens is not None:
        _cost_limit_gate(
            result, "max_effective_tokens", "effective_turn_zero_tokens",
            settings.max_effective_tokens, current, settings.allow_unknown,
        )
    if settings.max_catalogue_tokens is not None:
        _cost_limit_gate(
            result, "max_catalogue_tokens", "catalogue_tokens",
            settings.max_catalogue_tokens, current, settings.allow_unknown,
        )
    if settings.max_growth_percent is not None:
        _growth_gate(
            result, settings.max_growth_percent, current, lockfile,
            result.lockfile, settings.allow_unknown,
        )

    if run_drift:
        if lockfile is None:
            if settings.fail_on_drift:
                _unknown_gate(
                    result, "fail_on_drift",
                    f"No lockfile at {result.lockfile}, so drift cannot be checked. "
                    "Run 'toolledger snapshot' first.",
                    settings.allow_unknown,
                )
            else:
                _gate(
                    result, "fail_on_drift", "skipped",
                    f"No lockfile at {result.lockfile}; drift gate skipped. "
                    "Run 'toolledger snapshot' to enable it.",
                )
        else:
            diff = compute_diff(lockfile, current)
            details = {
                "changes": diff.summary(),
                "cannot_judge": diff.cannot_judge,
            }
            if diff.has_drift:
                summary = diff.summary()
                _gate(
                    result, "fail_on_drift", "fail",
                    f"{summary['changes']} unreviewed change(s) versus the lockfile "
                    f"({summary['high']} high, {summary['warning']} warning, "
                    f"{summary['info']} info). Run 'toolledger diff' to review, "
                    "then re-snapshot if intended.",
                    details,
                )
            elif diff.cannot_judge:
                _unknown_gate(
                    result, "fail_on_drift",
                    "No config drift, but tool-level drift cannot be judged for "
                    f"{len(diff.cannot_judge)} server(s) without tool data on "
                    "both sides.",
                    settings.allow_unknown, details,
                )
            else:
                _gate(result, "fail_on_drift", "pass", "No drift versus the lockfile.", details)
    if not result.gates:
        _gate(
            result, "no_gates", "skipped",
            "Every default gate was explicitly disabled and no other gate "
            "was specified; nothing was checked.",
        )
    return result
