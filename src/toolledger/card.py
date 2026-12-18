"""Score card assembly, grading, and rendering in every format.

The grade is a transparent deduction rubric documented in
docs/grading.md. Missing data never inflates the grade: when cost or
drift cannot be judged, the card is labeled provisional and the score
is capped. Every user-controlled string is escaped for the target
format, and secret values never reach this module at all.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

from . import __version__
from .cost import CostResult
from .diff import DiffResult
from .models import ScanResult
from .tokens import method_dict
from .unused import UnusedResult

GRADE_BANDS = ((90, "A"), (80, "B"), (70, "C"), (60, "D"), (0, "F"))

GRADE_COLORS = {
    "A": "#44cc11",
    "B": "#97ca00",
    "C": "#dfb317",
    "D": "#fe7d37",
    "F": "#e05d44",
    None: "#9f9f9f",
}

# Effective turn-zero bands use the worst client's high estimate.
EFFECTIVE_BANDS = (
    (2000, 0),
    (5000, 5),
    (10000, 10),
    (20000, 20),
    (40000, 30),
)

# No-evidence catalogue share bands, as a fraction of known catalogue.
NO_EVIDENCE_SHARE_BANDS = ((0.10, 0), (0.25, 5), (0.50, 10))

CAP_COST_PARTIALLY_UNKNOWN = 89
CAP_COST_FULLY_UNKNOWN = 79
CAP_DRIFT_UNJUDGED = 89


def grade_for_score(score: int) -> str:
    for floor, grade in GRADE_BANDS:
        if score >= floor:
            return grade
    return "F"


def _effective_points(worst_high: int) -> int:
    for ceiling, points in EFFECTIVE_BANDS:
        if worst_high <= ceiling:
            return points
    return 40


def _share_points(share: float) -> int:
    for ceiling, points in NO_EVIDENCE_SHARE_BANDS:
        if share < ceiling:
            return points
    return 15


@dataclass
class CardResult:
    data: dict = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    @property
    def grade(self) -> str | None:
        return self.data.get("grade")

    @property
    def has_problems(self) -> bool:
        drift = self.data.get("drift") or {}
        summary = self.data.get("summary") or {}
        return bool(
            self.problems
            or summary.get("config_errors")
            or summary.get("plaintext_secrets")
            or drift.get("status") == "drift"
        )

    def to_dict(self) -> dict:
        return self.data


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    kept = []
    for item in items:
        if item not in seen:
            seen.add(item)
            kept.append(item)
    return kept


def build_card(
    scan: ScanResult,
    cost: CostResult,
    unused: UnusedResult | None = None,
    diff: DiffResult | None = None,
    lockfile_name: str | None = None,
    problems: list[str] | None = None,
    date: str | None = None,
) -> CardResult:
    all_problems = _dedupe(list(problems or []))
    scan_summary = scan.summary()
    cost_summary = cost.summary()
    clients = cost.client_totals()
    deductions: list[dict] = []

    def deduct(code: str, label: str, points: int) -> None:
        if points > 0:
            deductions.append({"code": code, "label": label, "points": points})

    flags = [flag for server in scan.servers for flag in server.risk_flags]
    plaintext = [flag for flag in flags if flag.code == "plaintext_secret"]
    other_warnings = [
        flag
        for flag in flags
        if flag.severity == "warning" and flag.code != "plaintext_secret"
    ]
    info_flags = [flag for flag in flags if flag.severity == "info"]
    deduct(
        "plaintext_secrets",
        f"{len(plaintext)} plaintext secret(s) in config files",
        min(25 * len(plaintext), 50),
    )
    deduct(
        "risk_warnings",
        f"{len(other_warnings)} other risk warning(s)",
        min(5 * len(other_warnings), 20),
    )
    deduct(
        "info_flags",
        f"{len(info_flags)} info flag(s) such as auto-install runners",
        min(len(info_flags), 5),
    )
    deduct(
        "config_errors",
        f"{scan_summary['config_errors']} config file(s) could not be read",
        min(10 * scan_summary["config_errors"], 20),
    )

    known_clients = [
        client for client in clients if client["effective_turn_zero_tokens"]
    ]
    worst_effective = None
    if known_clients:
        worst = max(
            known_clients,
            key=lambda client: client["effective_turn_zero_tokens"]["high"],
        )
        worst_effective = {
            "client": worst["client"],
            "tokens": worst["effective_turn_zero_tokens"],
        }
        deduct(
            "effective_cost",
            "Effective turn-zero cost in the heaviest client "
            f"({worst['client']}: "
            f"{worst['effective_turn_zero_tokens']['low']:,}-"
            f"{worst['effective_turn_zero_tokens']['high']:,} tokens)",
            _effective_points(worst["effective_turn_zero_tokens"]["high"]),
        )

    # Unused section: only when evidence was enabled by the user.
    unused_data = None
    if unused is not None:
        cost_by_identity = {
            (entry.server.client, entry.server.name): entry
            for entry in cost.servers
        }
        no_evidence_low = 0
        no_evidence_high = 0
        no_evidence_priced = 0
        no_evidence_unpriced = 0
        for entry in unused.servers:
            if entry["status"] != "no_evidence":
                continue
            priced = cost_by_identity.get((entry["client"], entry["name"]))
            if priced is not None and priced.catalogue is not None:
                no_evidence_low += priced.catalogue.low
                no_evidence_high += priced.catalogue.high
                no_evidence_priced += 1
            else:
                no_evidence_unpriced += 1
        unused_data = {
            "status": unused.status,
            "summary": unused.summary(),
            "evidence_coverage": (
                unused.evidence.coverage_dict() if unused.evidence else None
            ),
            "no_evidence_catalogue_tokens": (
                {
                    "low": no_evidence_low,
                    "high": no_evidence_high,
                    "servers_priced": no_evidence_priced,
                    "servers_without_tool_data": no_evidence_unpriced,
                }
                if no_evidence_priced or no_evidence_unpriced
                else None
            ),
        }
        catalogue = cost_summary["catalogue_tokens"]
        if catalogue and catalogue["high"] > 0 and no_evidence_priced:
            share = no_evidence_high / catalogue["high"]
            unused_data["no_evidence_share_of_known_catalogue"] = round(share, 4)
            deduct(
                "no_evidence_cost",
                "Catalogue cost of servers with no evidence of use is "
                f"{share:.0%} of known catalogue cost",
                _share_points(share),
            )

    # Drift section: judged only when a lockfile was supplied and read.
    if diff is None:
        drift_data = {
            "status": "no_lockfile",
            "against": lockfile_name,
            "note": (
                "No lockfile found, so drift was not judged. Run "
                "'toolledger snapshot' to start tracking changes."
            ),
        }
    else:
        diff_summary = diff.summary()
        if diff.has_drift:
            status = "drift"
        elif diff.cannot_judge:
            status = "cannot_judge"
        else:
            status = "no_drift"
        drift_data = {
            "status": status,
            "against": lockfile_name,
            "summary": diff_summary,
            "changes": diff.changes,
            "cannot_judge": diff.cannot_judge,
            "cost_deltas": diff.cost_deltas,
        }
        deduct(
            "drift_high",
            f"{diff_summary['high']} high-severity drift change(s) "
            "versus the lockfile",
            min(10 * diff_summary["high"], 20),
        )
        deduct(
            "drift_warning",
            f"{diff_summary['warning']} warning drift change(s) "
            "versus the lockfile",
            min(3 * diff_summary["warning"], 9),
        )
        deduct(
            "drift_info",
            f"{diff_summary['info']} info drift change(s) versus the lockfile",
            min(diff_summary["info"], 3),
        )

    # Provisional caps: missing data must not inflate the grade.
    provisional_reasons: list[str] = []
    cap = 100
    servers = len(scan.servers)
    unknown_cost = cost_summary["servers_with_unknown_cost"]
    if servers and unknown_cost == servers:
        cap = min(cap, CAP_COST_FULLY_UNKNOWN)
        provisional_reasons.append(
            "Cost is unknown for every server; supply --tools-file or "
            "--probe to judge cost."
        )
    elif unknown_cost:
        cap = min(cap, CAP_COST_PARTIALLY_UNKNOWN)
        provisional_reasons.append(
            f"Cost is unknown for {unknown_cost} of {servers} server(s)."
        )
    if diff is None:
        cap = min(cap, CAP_DRIFT_UNJUDGED)
        provisional_reasons.append(
            "Drift was not judged because no lockfile exists yet."
        )
    elif diff.cannot_judge:
        cap = min(cap, CAP_DRIFT_UNJUDGED)
        provisional_reasons.append(
            "Tool-level drift could not be judged for "
            f"{len(diff.cannot_judge)} server(s) without tool data "
            "on both sides."
        )

    if servers == 0:
        score = None
        grade = None
        provisional_reasons.append("No MCP servers were found to grade.")
    else:
        raw_score = 100 - sum(item["points"] for item in deductions)
        score = max(0, min(raw_score, cap))
        grade = grade_for_score(score)

    unused_status = {entry["client"] + "\0" + entry["name"]: entry["status"]
                     for entry in (unused.servers if unused else [])}
    server_rows = []
    for entry in cost.servers:
        server = entry.server
        server_rows.append(
            {
                "client": server.client,
                "name": server.name,
                "transport": server.transport,
                "endpoint": server.endpoint,
                "source": server.source,
                "tool_count": len(entry.tools) if entry.known else None,
                "catalogue_tokens": (
                    entry.catalogue.to_dict() if entry.catalogue else None
                ),
                "effective_turn_zero_tokens": (
                    entry.effective.to_dict() if entry.effective else None
                ),
                "risk_flags": [
                    {"code": flag.code, "severity": flag.severity, "key": flag.key}
                    for flag in server.risk_flags
                ],
                "use_status": unused_status.get(
                    server.client + "\0" + server.name
                ),
            }
        )

    data = {
        "schema_version": 1,
        "command": "card",
        "toolledger_version": __version__,
        "grade": grade,
        "score": score,
        "provisional": bool(provisional_reasons),
        "provisional_reasons": provisional_reasons,
        "deductions": deductions,
        "summary": {
            "servers": servers,
            "clients_with_servers": scan_summary["clients_with_servers"],
            "known_tool_count": (
                cost_summary["known_tool_count"]
                if cost_summary["servers_with_known_cost"]
                else None
            ),
            "servers_with_known_cost": cost_summary["servers_with_known_cost"],
            "servers_with_unknown_cost": unknown_cost,
            "catalogue_tokens": cost_summary["catalogue_tokens"],
            "worst_client_effective_turn_zero": worst_effective,
            "plaintext_secrets": len(plaintext),
            "warnings": scan_summary["warnings"],
            "info_flags": scan_summary["info_flags"],
            "config_errors": scan_summary["config_errors"],
        },
        "clients": clients,
        "servers": server_rows,
        "top_tools": cost.top_tools(limit=5),
        "unused": unused_data,
        "drift": drift_data,
        "method": method_dict(),
        "problems": all_problems,
    }
    if date is not None:
        data["date"] = date
    return CardResult(data=data, problems=all_problems)


# Escaping helpers, one per output format.

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clean(value: object) -> str:
    # Strips terminal control characters from user-controlled strings.
    return _CONTROL_RE.sub("", str(value)).replace("\x1b", "")


def _esc_html(value: object) -> str:
    return html.escape(_clean(value), quote=True)


def _esc_xml(value: object) -> str:
    return html.escape(_clean(value), quote=True)


def _esc_md(value: object) -> str:
    text = _clean(value).replace("\r", " ").replace("\n", " ")
    for char in ("\\", "`", "[", "]", "<", ">", "|"):
        text = text.replace(char, "\\" + char)
    return text


def _fmt_range(tokens: dict | None) -> str:
    if tokens is None:
        return "unknown"
    return f"{tokens['low']:,}-{tokens['high']:,}"


def _grade_label(data: dict) -> str:
    if data["grade"] is None:
        return "No servers found"
    label = f"{data['grade']} ({data['score']}/100)"
    if data["provisional"]:
        label += " provisional"
    return label


def _drift_line(data: dict) -> str:
    drift = data["drift"]
    if drift["status"] == "no_lockfile":
        return "Drift: not judged (no lockfile yet)"
    if drift["status"] == "no_drift":
        return f"Drift: none versus {drift['against']}"
    if drift["status"] == "cannot_judge":
        count = drift["summary"]["servers_cannot_judge_tools"]
        return (
            f"Drift: no changes seen, but tool drift cannot be judged "
            f"for {count} server(s) versus {drift['against']}"
        )
    summary = drift["summary"]
    return (
        f"Drift: {summary['changes']} change(s) versus {drift['against']} "
        f"({summary['high']} high, {summary['warning']} warning, "
        f"{summary['info']} info)"
    )


def _unused_line(data: dict) -> str | None:
    unused = data["unused"]
    if unused is None:
        return "Unused: not assessed (opt in with --include-transcripts)"
    summary = unused["summary"]
    line = (
        f"Unused: {summary['no_evidence']} server(s) with no evidence of "
        f"use, {summary['used']} used, {summary['no_coverage']} with no "
        "evidence coverage"
    )
    cost = unused["no_evidence_catalogue_tokens"]
    if cost and cost["servers_priced"]:
        line += (
            f"; no-evidence catalogue cost {_fmt_range(cost)} tokens"
        )
    return line


def render_card_terminal(result: CardResult, color: bool = False) -> str:
    data = result.data
    summary = data["summary"]
    grade = _grade_label(data)
    if color and data["grade"] is not None:
        code = {"A": "32", "B": "32", "C": "33", "D": "33", "F": "31"}[data["grade"]]
        grade = f"\x1b[{code}m{grade}\x1b[0m"
    lines = [
        "toolledger card",
        "MCP configuration ledger. Reads your configs, runs nothing, "
        "sends nothing.",
        "",
        f"Grade: {grade}",
    ]
    if data.get("date"):
        lines.append(f"Date: {data['date']}")
    lines.append(
        f"{summary['servers']} server(s) across "
        f"{summary['clients_with_servers']} client(s)"
        + (
            f", {summary['known_tool_count']} known tool(s)"
            if summary["known_tool_count"] is not None
            else ", tool count unknown"
        )
        + "."
    )
    if summary["plaintext_secrets"]:
        lines.append(
            f"WARNING: {summary['plaintext_secrets']} plaintext secret(s) "
            "in config files, flagged by key name only. Values were not "
            "printed or stored."
        )
    if data["clients"]:
        lines.extend(["", "Client            Servers  Tools  Catalogue      Effective"])
        for client in data["clients"]:
            tools = (
                str(client["tool_count"])
                if client["tool_count"] is not None
                else "?"
            )
            lines.append(
                f"{_clean(client['client'])[:16]:<16}  "
                f"{client['servers']:>7}  {tools:>5}  "
                f"{_fmt_range(client['catalogue_tokens']):>13}  "
                f"{_fmt_range(client['effective_turn_zero_tokens']):>13}"
            )
        lines.append("Token ranges are estimates; effective is turn-zero cost.")
    lines.extend(["", _unused_line(data), _drift_line(data)])
    if data["deductions"]:
        lines.extend(["", "Deductions"])
        for item in data["deductions"]:
            lines.append(f"  -{item['points']}  {_clean(item['label'])}")
    if data["provisional"]:
        lines.extend(["", "Provisional grade, missing data caps the score:"])
        lines.extend(f"  {_clean(reason)}" for reason in data["provisional_reasons"])
    if data["problems"]:
        lines.extend(["", "Problems"])
        lines.extend(f"  {_clean(problem)}" for problem in data["problems"])
    lines.extend(
        [
            "",
            "Method: token ranges from compact JSON of name, description, "
            "and inputSchema, divided by 4.5 to 3.5 chars per token. "
            "Grading rubric: docs/grading.md.",
        ]
    )
    return "\n".join(lines) + "\n"


def render_card_markdown(result: CardResult) -> str:
    data = result.data
    summary = data["summary"]
    lines = [
        "## toolledger card",
        "",
        f"**Grade: {_esc_md(_grade_label(data))}**"
        + (f" · {_esc_md(data['date'])}" if data.get("date") else ""),
        "",
        (
            f"{summary['servers']} server(s) across "
            f"{summary['clients_with_servers']} client(s)"
            + (
                f", {summary['known_tool_count']} known tool(s)."
                if summary["known_tool_count"] is not None
                else ", tool count unknown."
            )
        ),
    ]
    if summary["plaintext_secrets"]:
        lines.extend(
            [
                "",
                f"> Warning: {summary['plaintext_secrets']} plaintext "
                "secret(s) in config files, flagged by key name only.",
            ]
        )
    if data["clients"]:
        lines.extend(
            [
                "",
                "| Client | Servers | Tools | Catalogue tokens | "
                "Effective turn-zero tokens |",
                "| --- | ---: | ---: | ---: | ---: |",
            ]
        )
        for client in data["clients"]:
            tools = (
                str(client["tool_count"])
                if client["tool_count"] is not None
                else "unknown"
            )
            lines.append(
                f"| {_esc_md(client['client'])} | {client['servers']} | "
                f"{tools} | {_fmt_range(client['catalogue_tokens'])} | "
                f"{_fmt_range(client['effective_turn_zero_tokens'])} |"
            )
    lines.extend(
        ["", f"- {_esc_md(_unused_line(data))}", f"- {_esc_md(_drift_line(data))}"]
    )
    if data["deductions"]:
        lines.extend(["", "Deductions:"])
        for item in data["deductions"]:
            lines.append(f"- -{item['points']} {_esc_md(item['label'])}")
    if data["provisional"]:
        lines.extend(["", "Provisional grade, missing data caps the score:"])
        lines.extend(
            f"- {_esc_md(reason)}" for reason in data["provisional_reasons"]
        )
    if data["problems"]:
        lines.extend(["", "Problems:"])
        lines.extend(f"- {_esc_md(problem)}" for problem in data["problems"])
    lines.extend(
        [
            "",
            "Token ranges are estimates (compact JSON of name, description, "
            "and inputSchema, divided by 4.5 to 3.5 chars per token). "
            "Reads your configs, runs nothing, sends nothing.",
        ]
    )
    return "\n".join(lines) + "\n"


def render_card_html(result: CardResult) -> str:
    data = result.data
    summary = data["summary"]
    grade = data["grade"] or "?"
    color = GRADE_COLORS[data["grade"]]
    client_rows = "".join(
        "<tr>"
        f"<td>{_esc_html(client['client'])}</td>"
        f"<td>{client['servers']}</td>"
        f"<td>{client['tool_count'] if client['tool_count'] is not None else 'unknown'}</td>"
        f"<td>{_fmt_range(client['catalogue_tokens'])}</td>"
        f"<td>{_fmt_range(client['effective_turn_zero_tokens'])}</td>"
        "</tr>"
        for client in data["clients"]
    )
    deduction_items = "".join(
        f"<li>-{item['points']} {_esc_html(item['label'])}</li>"
        for item in data["deductions"]
    )
    provisional_items = "".join(
        f"<li>{_esc_html(reason)}</li>" for reason in data["provisional_reasons"]
    )
    problem_items = "".join(
        f"<li>{_esc_html(problem)}</li>" for problem in data["problems"]
    )
    warning = ""
    if summary["plaintext_secrets"]:
        warning = (
            '<p class="warn">Warning: '
            f"{summary['plaintext_secrets']} plaintext secret(s) in config "
            "files, flagged by key name only. Values were not printed or "
            "stored.</p>"
        )
    date_line = (
        f'<p class="sub">{_esc_html(data["date"])}</p>' if data.get("date") else ""
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>toolledger card</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 2rem auto; max-width: 44rem;
  padding: 0 1rem; color: #1a1a1a; background: #ffffff; }}
.card {{ border: 1px solid #d0d0d0; border-radius: 12px; padding: 1.5rem; }}
.head {{ display: flex; gap: 1.25rem; align-items: center; }}
.grade {{ width: 5rem; height: 5rem; border-radius: 50%; flex: none;
  background: {color}; color: #ffffff; font-size: 2.5rem; font-weight: 700;
  display: flex; align-items: center; justify-content: center; }}
h1 {{ font-size: 1.4rem; margin: 0 0 0.25rem; }}
.sub {{ color: #555555; margin: 0.15rem 0; }}
.warn {{ background: #fdecea; border: 1px solid #e05d44; border-radius: 8px;
  padding: 0.75rem 1rem; }}
table {{ border-collapse: collapse; width: 100%; margin: 1rem 0; }}
th, td {{ border-bottom: 1px solid #e0e0e0; padding: 0.4rem 0.6rem;
  text-align: left; }}
th {{ color: #555555; font-weight: 600; }}
footer {{ color: #555555; font-size: 0.85rem; margin-top: 1.25rem; }}
</style>
</head>
<body>
<div class="card">
<div class="head">
<div class="grade">{_esc_html(grade)}</div>
<div>
<h1>toolledger card: {_esc_html(_grade_label(data))}</h1>
<p class="sub">MCP configuration ledger. Reads your configs, runs
nothing, sends nothing.</p>
{date_line}
<p class="sub">{summary['servers']} server(s) across
{summary['clients_with_servers']} client(s).</p>
</div>
</div>
{warning}
<table>
<thead><tr><th>Client</th><th>Servers</th><th>Tools</th>
<th>Catalogue tokens</th><th>Effective turn-zero tokens</th></tr></thead>
<tbody>{client_rows}</tbody>
</table>
<p>{_esc_html(_unused_line(data))}</p>
<p>{_esc_html(_drift_line(data))}</p>
{('<h2>Deductions</h2><ul>' + deduction_items + '</ul>') if deduction_items else ''}
{('<h2>Provisional grade</h2><p>Missing data caps the score:</p><ul>' + provisional_items + '</ul>') if provisional_items else ''}
{('<h2>Problems</h2><ul>' + problem_items + '</ul>') if problem_items else ''}
<footer>Token ranges are estimates from compact JSON of name, description,
and inputSchema, divided by 4.5 to 3.5 chars per token. Effective cost
uses the dated deferral model in docs/cost-model.md. Grading rubric:
docs/grading.md.</footer>
</div>
</body>
</html>
"""


def _truncate(text: str, limit: int) -> str:
    text = _clean(text)
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def render_card_svg(result: CardResult) -> str:
    data = result.data
    summary = data["summary"]
    grade = data["grade"] or "?"
    color = GRADE_COLORS[data["grade"]]
    rows: list[str] = []
    for client in data["clients"]:
        rows.append(
            f"{_truncate(client['client'], 22)}: {client['servers']} server(s), "
            f"catalogue {_fmt_range(client['catalogue_tokens'])}, "
            f"effective {_fmt_range(client['effective_turn_zero_tokens'])} tokens"
        )
    rows.append(_truncate(_unused_line(data), 92))
    rows.append(_truncate(_drift_line(data), 92))
    if summary["plaintext_secrets"]:
        rows.append(
            f"WARNING: {summary['plaintext_secrets']} plaintext secret(s) "
            "in config files"
        )
    if data["provisional"]:
        rows.append("Provisional grade: missing data caps the score")
    height = 190 + 26 * len(rows)
    text_rows = "".join(
        f'<text x="36" y="{168 + 26 * index}" font-size="16" '
        f'fill="#1a1a1a">{_esc_xml(row)}</text>'
        for index, row in enumerate(rows)
    )
    date_text = (
        f'<text x="764" y="52" font-size="14" fill="#555555" '
        f'text-anchor="end">{_esc_xml(data["date"])}</text>'
        if data.get("date")
        else ""
    )
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="800" height="{height}" viewBox="0 0 800 {height}" role="img" aria-label="toolledger card grade {_esc_xml(grade)}">
<rect x="1" y="1" width="798" height="{height - 2}" rx="14" fill="#ffffff" stroke="#d0d0d0"/>
<circle cx="84" cy="84" r="48" fill="{color}"/>
<text x="84" y="102" font-family="system-ui, sans-serif" font-size="52" font-weight="700" fill="#ffffff" text-anchor="middle">{_esc_xml(grade)}</text>
<text x="156" y="70" font-family="system-ui, sans-serif" font-size="28" font-weight="700" fill="#1a1a1a">toolledger card: {_esc_xml(_grade_label(data))}</text>
<text x="156" y="100" font-family="system-ui, sans-serif" font-size="16" fill="#555555">MCP configuration ledger. Reads your configs, runs nothing, sends nothing.</text>
<text x="156" y="128" font-family="system-ui, sans-serif" font-size="16" fill="#1a1a1a">{summary['servers']} server(s) across {summary['clients_with_servers']} client(s)</text>
{date_text}
<g font-family="system-ui, sans-serif">{text_rows}</g>
</svg>
"""


def _compact_tokens(value: int) -> str:
    if value >= 10000:
        return f"{value / 1000:.0f}k"
    if value >= 1000:
        return f"{value / 1000:.1f}k"
    return str(value)


def badge_value(result: CardResult) -> str:
    data = result.data
    if data["grade"] is None:
        return "no servers"
    grade = data["grade"] + ("*" if data["provisional"] else "")
    worst = data["summary"]["worst_client_effective_turn_zero"]
    if worst is None:
        return f"{grade} cost unknown"
    return f"{grade} {_compact_tokens(worst['tokens']['high'])} tok"


def render_badge_svg(result: CardResult) -> str:
    label = "toolledger"
    value = badge_value(result)
    color = GRADE_COLORS[result.data["grade"]]
    label_width = int(10 + len(label) * 6.5)
    value_width = int(10 + len(value) * 6.5)
    width = label_width + value_width
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="20" viewBox="0 0 {width} 20" role="img" aria-label="{_esc_xml(label)}: {_esc_xml(value)}">
<title>{_esc_xml(label)}: {_esc_xml(value)}</title>
<linearGradient id="s" x2="0" y2="100%"><stop offset="0" stop-color="#bbb" stop-opacity=".1"/><stop offset="1" stop-opacity=".1"/></linearGradient>
<clipPath id="r"><rect width="{width}" height="20" rx="3" fill="#fff"/></clipPath>
<g clip-path="url(#r)">
<rect width="{label_width}" height="20" fill="#555"/>
<rect x="{label_width}" width="{value_width}" height="20" fill="{color}"/>
<rect width="{width}" height="20" fill="url(#s)"/>
</g>
<g fill="#fff" text-anchor="middle" font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="11">
<text x="{label_width / 2:.1f}" y="15" fill="#010101" fill-opacity=".3">{_esc_xml(label)}</text>
<text x="{label_width / 2:.1f}" y="14">{_esc_xml(label)}</text>
<text x="{label_width + value_width / 2:.1f}" y="15" fill="#010101" fill-opacity=".3">{_esc_xml(value)}</text>
<text x="{label_width + value_width / 2:.1f}" y="14">{_esc_xml(value)}</text>
</g>
</svg>
"""
