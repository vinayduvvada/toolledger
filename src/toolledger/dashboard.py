"""Visual HTML report: one self-contained dashboard file.

The page renders scan, cost, unused evidence, drift, and the score
card grade as charts and sections a user can open in any browser.
Everything is inline: CSS in a style tag, charts as inline SVG or
CSS bars, and a small script that only filters and expands sections.
All data is rendered server-side, so the page is fully readable with
JavaScript disabled, and a Content-Security-Policy meta tag blocks
external loads. Secret values never reach this module.
"""

from __future__ import annotations

import html
import re

from . import __version__
from .card import GRADE_COLORS, CardResult
from .cost import CostResult
from .diff import DiffResult
from .models import ScanResult
from .tokens import deferral_for
from .unused import UnusedResult

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Plain-language explanation and fix for each risk flag code.
FLAG_GUIDE = {
    "plaintext_secret": (
        "Plaintext secret in a config file",
        "A value that looks like a real credential is stored directly "
        "in the config. Anyone who can read the file, a backup, or a "
        "synced copy gets the credential.",
        "Replace the value with an environment reference such as "
        "${API_KEY}, or move it to a secret store, then rotate the "
        "credential because it has been sitting in plaintext.",
    ),
    "non_https_remote": (
        "Remote server over plain HTTP",
        "Traffic to this server is not encrypted, so tool calls and "
        "results can be read or changed in transit.",
        "Switch the URL to HTTPS, or keep the server on localhost only.",
    ),
    "shell_wrapped_command": (
        "Server launched through a shell",
        "The server starts via a shell command line, which makes the "
        "real command harder to review and easier to tamper with.",
        "Launch the server binary directly with an argument list "
        "instead of a shell wrapper.",
    ),
    "auto_install_runner": (
        "Auto-install runner fetches code at launch",
        "A runner such as npx -y or uvx downloads and runs the server "
        "package each launch. Unpinned, the code can change silently "
        "between runs.",
        "Pin an exact version in the config, or install the server "
        "once and point the config at the installed binary.",
    ),
    "missing_command_or_url": (
        "Server has neither a command nor a URL",
        "The entry cannot start as configured. It is dead weight in "
        "the config and may confuse other tooling.",
        "Add the missing command or URL, or remove the entry.",
    ),
    "invalid_server_config": (
        "Malformed server entry",
        "The entry is not shaped like a server config, so the client "
        "will likely ignore it or fail to start it.",
        "Fix the entry to match the client config format, or remove it.",
    ),
    "disabled": (
        "Server is disabled",
        "The server is configured but switched off. It costs no "
        "context while disabled, but it is still configured surface "
        "that can be re-enabled.",
        "Remove it if you no longer use it, or leave it disabled on "
        "purpose.",
    ),
}

# What fixing each deduction involves, shown beside recoverable points.
DEDUCTION_FIXES = {
    "plaintext_secrets": "Move each flagged value to an environment "
    "reference or secret store, then rotate it.",
    "risk_warnings": "Work through the risk section below; each flag "
    "explains what to change.",
    "info_flags": "Pin auto-install runners to exact versions, or "
    "remove disabled servers you no longer need.",
    "config_errors": "Fix or remove the config files that could not "
    "be read; they are listed under problems.",
    "effective_cost": "Remove or disable heavy servers in the heaviest "
    "client, or prefer clients that defer tool loading.",
    "no_evidence_cost": "Disable servers with no evidence of use, or "
    "keep them knowingly; the unused section names them.",
    "drift_high": "Review each high-severity change in the drift "
    "section, then re-run snapshot once you accept them.",
    "drift_warning": "Review the warning drift changes, then re-run "
    "snapshot once you accept them.",
    "drift_info": "Re-run snapshot to record the accepted changes.",
}



# Plain-language title shown first for each deduction code.
DEDUCTION_TITLES = {
    "plaintext_secrets": "Passwords or keys sitting in plain text",
    "risk_warnings": "Safety warnings to fix",
    "info_flags": "Small setup risks, such as unpinned downloads",
    "config_errors": "Config files that could not be read",
    "effective_cost": "A lot of tool text loaded at chat start",
    "no_evidence_cost": "Servers with no sign of being used",
    "drift_high": "Important changes since your snapshot",
    "drift_warning": "Changes since your snapshot to review",
    "drift_info": "Minor changes since your snapshot",
}


# Hover/focus suggestion for each section and key term. Shown as a
# tooltip and as a native title, so it works with or without CSS.
TIPS = {
    "grade": "Fix the top item first. Each item says how many points "
             "you get back and exactly what to change.",
    "clients": "Grey bar is everything packed, blue bar is what loads "
               "at chat start. Short blue bar is good. To shrink it, "
               "remove heavy servers from that app.",
    "servers": "Click a server to see its tools. The longest bars are "
               "the tools eating the most space. Ask if you need them.",
    "risk": "Fix warnings first, especially keys in plain text. Info "
            "items are small risks, such as downloads that are not "
            "pinned to a version.",
    "unused": "Servers with no sign of use still take space. Disable "
              "one, work as usual, and remove it if nothing breaks.",
    "drift": "Anything that changed since your saved snapshot. A "
             "changed tool description deserves a read before you "
             "trust it again.",
    "words": "Plain meanings for every technical term in this report.",
    "catalogue": "Catalogue cost: every tool description added "
                 "together, in full. The worst case.",
    "effective": "Effective turn-zero cost: what loads before your "
                 "first message. Lower is better.",
    "secrets": "Plaintext secrets: passwords or keys written directly "
               "in a config file. Move them to environment variables.",
    "drift_stat": "Drift: changes since your saved snapshot "
                  "(lockfile). Run toolledger snapshot to record one.",
    "provisional": "Provisional: some checks could not run yet, so "
                   "the grade is capped. It can rise once they run.",
}


def _term(plain: str, technical: str, tip_key: str) -> str:
    # Plain words first, technical term beside them, suggestion on hover.
    tip = TIPS.get(tip_key, "")
    return (
        f'<span class="term" tabindex="0" title="{_esc(tip)}" '
        f'data-tip="{_esc(tip)}">{_esc(plain)} '
        f'<span class="term-tech">({_esc(technical)})</span></span>'
    )


def _heading(plain: str, technical: str, tip_key: str) -> str:
    return f"<h2>{_term(plain, technical, tip_key)}</h2>"


def _clean(value: object) -> str:
    # Strips terminal control characters from user-controlled strings.
    return _CONTROL_RE.sub("", str(value)).replace("\x1b", "")


def _esc(value: object) -> str:
    return html.escape(_clean(value), quote=True)


def _fmt_range(tokens: dict | None) -> str:
    if tokens is None:
        return "unknown"
    return f"{tokens['low']:,}-{tokens['high']:,}"


def _fmt_signed(value: int) -> str:
    return f"+{value:,}" if value > 0 else f"{value:,}"


def _bar_width(value: int, maximum: int) -> float:
    if maximum <= 0 or value <= 0:
        return 0.0
    return round(100.0 * value / maximum, 2)


def _grade_block(card: CardResult) -> str:
    data = card.data
    grade = data["grade"]
    score = data["score"]
    color = GRADE_COLORS[grade]
    letter = grade if grade is not None else "?"
    score_text = f"{score} / 100" if score is not None else "no servers"
    provisional = (
        '<div class="grade-provisional">provisional</div>'
        if data["provisional"] and grade is not None
        else ""
    )
    return (
        '<div class="grade-block" '
        f'style="border-top: 4px solid {color}">'
        f'<div class="grade-letter">{_esc(letter)}</div>'
        f'<div class="grade-score">{_esc(score_text)}</div>'
        f"{provisional}</div>"
    )


def _stat(label: str, value: str, note: str = "", tone: str = "") -> str:
    note_html = f'<span class="stat-note">{_esc(note)}</span>' if note else ""
    tone_class = f" stat-{tone}" if tone else ""
    return (
        f'<div class="stat{tone_class}"><span class="stat-value">'
        f"{_esc(value)}</span>"
        f'<span class="stat-label">{_esc(label)}</span>{note_html}</div>'
    )



def _plain_summary(card: CardResult) -> str:
    # One short paragraph a non-specialist can read first.
    data = card.data
    summary = data["summary"]
    if data["grade"] is None:
        return (
            '<p class="plain-summary"><strong>In plain words:</strong> '
            "no MCP servers were found, so there is nothing to grade. "
            "An MCP server is a small add-on that gives an AI app extra "
            "tools, such as reading files or searching a codebase.</p>"
        )
    sentences = [
        f"You have {summary['servers']} MCP server(s) configured. "
        "Each server gives your AI app extra tools, and every tool "
        "comes with a written description the AI has to read."
    ]
    catalogue = summary["catalogue_tokens"]
    if catalogue:
        words_low = round(catalogue["low"] * 0.75 / 100) * 100
        words_high = round(catalogue["high"] * 0.75 / 100) * 100
        sentences.append(
            f"All the tool descriptions together take about "
            f"{_fmt_range(catalogue)} tokens, roughly "
            f"{words_low:,}-{words_high:,} words of the AI's working "
            "memory, before you type anything."
        )
    top = data["top_tools"][0] if data["top_tools"] else None
    if top:
        sentences.append(
            f"The single heaviest tool is {top['name']} on "
            f"{top['server']} at {_fmt_range(top['tokens'])} tokens."
        )
    if summary["plaintext_secrets"]:
        sentences.append(
            f"Most urgent: {summary['plaintext_secrets']} key(s) or "
            "password(s) sit in plain text in a config file. Fix "
            "those first, in the safety section below."
        )
    elif data["deductions"]:
        sentences.append(
            "Nothing urgent was found. The section below, What to fix "
            "first, lists the small improvements in order."
        )
    else:
        sentences.append("Nothing needs fixing right now.")
    if data["provisional"]:
        sentences.append(
            "The grade is provisional, meaning some checks could not "
            "run yet, so the real grade may be higher once they do."
        )
    body = " ".join(_esc(sentence) for sentence in sentences)
    return (
        '<p class="plain-summary"><strong>In plain words:</strong> '
        f"{body}</p>"
    )


def _header(scan: ScanResult, card: CardResult) -> str:
    data = card.data
    summary = data["summary"]
    drift = data["drift"]
    if drift["status"] == "no_lockfile":
        drift_value, drift_note = "not judged", "no lockfile yet"
    elif drift["status"] == "no_drift":
        drift_value, drift_note = "none", f"versus {drift['against']}"
    elif drift["status"] == "cannot_judge":
        drift_value = "cannot judge"
        drift_note = "tool data missing on one side"
    else:
        count = drift["summary"]["changes"]
        drift_value = f"{count} change" + ("" if count == 1 else "s")
        drift_note = f"versus {drift['against']}"
    worst = summary["worst_client_effective_turn_zero"]
    if worst is None:
        effective_value, effective_note = "unknown", "supply tool data"
    else:
        effective_value = _fmt_range(worst["tokens"]) + " tok"
        effective_note = f"heaviest client: {worst['client']}"
    tools = summary["known_tool_count"]
    stats = "".join(
        [
            _stat("servers", str(summary["servers"]),
                  f"across {summary['clients_with_servers']} client(s)"),
            _stat("known tools",
                  str(tools) if tools is not None else "unknown",
                  "priced, summed across clients" if tools is not None
                  else "supply tool data"),
            _stat("loaded at chat start (effective turn-zero)", effective_value,
                  effective_note),
            _stat("all tool descriptions (catalogue)",
                  _fmt_range(summary["catalogue_tokens"])
                  + (" tok" if summary["catalogue_tokens"] else ""),
                  "summed across clients"),
            _stat("keys in plain text (plaintext secrets)", str(summary["plaintext_secrets"]),
                  "flagged by key name only",
                  tone="bad" if summary["plaintext_secrets"] else "good"),
            _stat("changes since snapshot (drift)", drift_value, drift_note,
                  tone="bad" if drift["status"] == "drift" else ""),
        ]
    )
    provisional = ""
    if data["provisional"]:
        reasons = "".join(
            f"<li>{_esc(reason)}</li>" for reason in data["provisional_reasons"]
        )
        provisional = (
            '<div class="provisional"><strong>Provisional grade.</strong> '
            "Missing data caps the score. Supplying it can raise the "
            f"cap.<ul>{reasons}</ul></div>"
        )
    date_line = (
        f'<p class="sub">{_esc(data["date"])}</p>' if data.get("date") else ""
    )
    grade_text = (
        f"Grade {data['grade']} ({data['score']}/100)"
        if data["grade"] is not None
        else "No servers found to grade"
    )
    if data["provisional"] and data["grade"] is not None:
        grade_text += ", provisional"
    return (
        '<header class="hero">'
        f'<div class="hero-main">{_grade_block(card)}'
        '<div class="hero-text">'
        "<h1>toolledger report</h1>"
        '<p class="command-line">$ toolledger report</p>'
        '<p class="sub">MCP configuration ledger. Reads your configs, '
        "runs nothing, sends nothing.</p>"
        f"{date_line}"
        f'<p class="grade-line">{_esc(grade_text)}</p>'
        f"{_plain_summary(card)}"
        "</div></div>"
        f"{provisional}"
        f'<div class="stats">{stats}</div>'
        "</header>"
    )


def _client_chart(card: CardResult) -> str:
    clients = card.data["clients"]
    if not clients:
        return (
            '<section id="clients">'
            + _heading("How much space tools take in each app",
                       + "catalogue vs effective turn-zero cost", "clients")
            + "<p>No MCP servers were found in any client config.</p></section>"
        )
    known = [c for c in clients if c["catalogue_tokens"]]
    maximum = max((c["catalogue_tokens"]["high"] for c in known), default=0)
    label_width = 150
    chart_width = 430
    value_width = 150
    width = label_width + chart_width + value_width
    row_height = 56
    height = 34 + row_height * len(clients)
    parts = [
        f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" '
        'aria-label="Catalogue versus effective turn-zero token cost '
        'per client">',
        "<title>Catalogue versus effective turn-zero cost per client</title>",
        f'<rect x="{label_width}" y="6" width="12" height="12" '
        'class="bar-catalogue"/>',
        f'<text x="{label_width + 18}" y="17" class="chart-text">'
        "Catalogue (all tools in full)</text>",
        f'<rect x="{label_width + 235}" y="6" width="12" height="12" '
        'class="bar-effective"/>',
        f'<text x="{label_width + 253}" y="17" class="chart-text">'
        "Effective turn-zero</text>",
    ]
    for index, client in enumerate(clients):
        top = 34 + index * row_height
        mode, _note = deferral_for(client["client"])
        parts.append(
            f'<text x="0" y="{top + 16}" class="chart-label">'
            f"{_esc(client['client'])}</text>"
        )
        partial = ""
        if client["servers_with_unknown_cost"]:
            partial = (
                f", {client['servers_with_known_cost']} of "
                f"{client['servers']} priced"
            )
        parts.append(
            f'<text x="0" y="{top + 34}" class="chart-sub">'
            f"{_esc(mode)} loading, {client['servers']} server(s)"
            f"{_esc(partial)}</text>"
        )
        catalogue = client["catalogue_tokens"]
        effective = client["effective_turn_zero_tokens"]
        if catalogue is None or maximum <= 0:
            parts.append(
                f'<text x="{label_width}" y="{top + 24}" class="chart-text">'
                "unknown, no tool data for this client</text>"
            )
            continue
        for offset, tokens, css in (
            (0, catalogue, "bar-catalogue"),
            (20, effective, "bar-effective"),
        ):
            high_width = chart_width * tokens["high"] / maximum
            low_width = chart_width * tokens["low"] / maximum
            parts.append(
                f'<rect x="{label_width}" y="{top + offset}" '
                f'width="{high_width:.1f}" height="14" '
                f'class="{css} bar-range"/>'
            )
            parts.append(
                f'<rect x="{label_width}" y="{top + offset}" '
                f'width="{low_width:.1f}" height="14" class="{css}"/>'
            )
            parts.append(
                f'<text x="{label_width + high_width + 8:.1f}" '
                f'y="{top + offset + 12}" class="chart-text">'
                f"{_fmt_range(tokens)}</text>"
            )
    parts.append("</svg>")
    rows = []
    for client in clients:
        mode, note = deferral_for(client["client"])
        partial = ""
        if client["servers_with_unknown_cost"]:
            partial = (
                f" Partial: {client['servers_with_known_cost']} of "
                f"{client['servers']} server(s) priced."
            )
        rows.append(
            "<tr>"
            f"<td>{_esc(client['client'])}</td>"
            f"<td>{_esc(mode)}</td>"
            f"<td>{client['servers']}</td>"
            f"<td>{client['tool_count'] if client['tool_count'] is not None else 'unknown'}</td>"
            f"<td>{_fmt_range(client['catalogue_tokens'])}</td>"
            f"<td>{_fmt_range(client['effective_turn_zero_tokens'])}</td>"
            f"<td>{_esc(note + partial)}</td>"
            "</tr>"
        )
    table = (
        '<div class="table-wrap"><table>'
        "<thead><tr><th>Client</th><th>Turn-zero loading</th>"
        "<th>Servers</th><th>Tools</th><th>Catalogue tokens</th>"
        "<th>Effective tokens</th><th>Model note</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )
    return (
        '<section id="clients">' + _heading("How much space tools take in each app", "catalogue vs effective turn-zero cost", "clients")
        + "<p>Think of it as luggage. The grey bar is everything you "
        "packed: every tool description in full (catalogue cost). "
        "The blue bar is what the app actually carries at the start "
        "of a chat (effective turn-zero cost). A short blue bar is "
        "good. Solid bar ends at the low estimate, the lighter "
        "extension reaches the high estimate.</p>"
        + "".join(parts)
        + table
        + "</section>"
    )


def _server_section(cost: CostResult, card: CardResult) -> str:
    known = cost.known_servers
    unknown = [entry for entry in cost.servers if not entry.known]
    top = {
        (item["client"], item["server"], item["name"])
        for item in card.data["top_tools"]
    }
    parts = ['<section id="servers">' + _heading("Each server and its tools", "cost by server and tool", "servers")]
    if cost.servers:
        parts.append(
            '<div class="tools-row">'
            '<label>Filter servers <input type="search" id="server-filter" '
            'placeholder="Type a server, client, or tool name"></label>'
            '<button type="button" id="expand-all">Expand all</button>'
            '<button type="button" id="collapse-all">Collapse all</button>'
            "</div>"
        )
    if known:
        max_server = max(entry.catalogue.high for entry in known)
        max_tool = max(
            (tool["tokens"]["high"] for entry in known for tool in entry.tools),
            default=0,
        )
        for entry in known:
            server = entry.server
            search_text = " ".join(
                [server.client, server.name, server.endpoint]
                + [tool["name"] for tool in entry.tools]
            ).lower()
            tool_rows = []
            for tool in entry.tools:
                badge = (
                    ' <span class="pill pill-top">top tool</span>'
                    if (server.client, server.name, tool["name"]) in top
                    else ""
                )
                width = _bar_width(tool["tokens"]["high"], max_tool)
                tool_rows.append(
                    '<li class="tool-row">'
                    f'<span class="tool-name">{_esc(tool["name"])}{badge}</span>'
                    f'<span class="bar-track"><span class="bar-fill '
                    f'bar-tool" style="width:{width}%"></span></span>'
                    f'<span class="tool-cost">{_fmt_range(tool["tokens"])}'
                    " tok</span></li>"
                )
            width = _bar_width(entry.catalogue.high, max_server)
            parts.append(
                f'<details class="server" data-search="{_esc(search_text)}">'
                '<summary title="Click to see this server tools. Longest bars eat the most space.">'
                f'<span class="server-name">{_esc(server.name)}</span>'
                f'<span class="pill">{_esc(server.client)}</span>'
                f'<span class="server-meta">{len(entry.tools)} tool(s), '
                f"{_esc(server.transport)}, {_esc(server.endpoint)}</span>"
                f'<span class="bar-track server-track">'
                f'<span class="bar-fill bar-server" style="width:{width}%">'
                "</span></span>"
                f'<span class="server-cost">catalogue '
                f"{_fmt_range(entry.catalogue.to_dict())} tok, effective "
                f"{_fmt_range(entry.effective.to_dict())} tok</span>"
                "</summary>"
                f'<ul class="tool-list">{"".join(tool_rows)}</ul>'
                "</details>"
            )
    else:
        parts.append(
            "<p>No server has priced tool data yet, so there are no "
            "cost bars to draw. Supply tool definitions with "
            "<code>--tools-file</code>, or opt into <code>--probe</code> "
            "to list tools with per-server consent.</p>"
        )
    if unknown:
        items = []
        for entry in unknown:
            server = entry.server
            search_text = f"{server.client} {server.name} {server.endpoint}".lower()
            reason = entry.problem or (
                "No tool definitions were supplied for this server."
            )
            items.append(
                f'<li data-search="{_esc(search_text)}">'
                f"<strong>{_esc(server.name)}</strong> "
                f'<span class="pill">{_esc(server.client)}</span> '
                f"{_esc(server.transport)}, {_esc(server.endpoint)}. "
                f"{_esc(reason)}</li>"
            )
        parts.append(
            '<div class="unknown-box"><h3>Unknown cost</h3>'
            "<p>These servers are configured but unpriced. Unknown is "
            "not zero: their tools still cost context in clients that "
            "load them. Get numbers with <code>--tools-file</code> or "
            "consent-gated <code>--probe</code>.</p>"
            f"<ul>{''.join(items)}</ul></div>"
        )
    if card.data["top_tools"]:
        items = "".join(
            f"<li><strong>{_esc(item['name'])}</strong> on "
            f"{_esc(item['server'])} ({_esc(item['client'])}): "
            f"{_fmt_range(item['tokens'])} tok</li>"
            for item in card.data["top_tools"]
        )
        parts.append(f"<h3>Heaviest tools</h3><ol>{items}</ol>")
    parts.append("</section>")
    return "".join(parts)


def _risk_section(scan: ScanResult) -> str:
    flagged = [
        (server, flag) for server in scan.servers for flag in server.risk_flags
    ]
    parts = ['<section id="risk">' + _heading("Safety warnings", "risk flags", "risk")]
    if not flagged:
        parts.append(
            '<p class="clean">No risk flags. No plaintext secrets, shell '
            "wrappers, plain HTTP remotes, or auto-install runners were "
            "found in the configs scanned.</p></section>"
        )
        return "".join(parts)
    order = {"warning": 0, "info": 1}
    flagged.sort(
        key=lambda pair: (
            0 if pair[1].code == "plaintext_secret" else 1,
            order.get(pair[1].severity, 2),
            pair[1].code,
            pair[0].client,
            pair[0].name.lower(),
        )
    )
    current_severity = None
    for server, flag in flagged:
        if flag.severity != current_severity:
            if current_severity is not None:
                parts.append("</div>")
            current_severity = flag.severity
            heading = (
                "Warnings, fix these" if flag.severity == "warning"
                else "Info, review when convenient"
            )
            parts.append(
                f'<h3>{heading}</h3><div class="flag-group '
                f'flag-{_esc(flag.severity)}">'
            )
        title, what, fix = FLAG_GUIDE.get(
            flag.code,
            (flag.code, "This pattern was flagged during the scan.",
             "Review the server entry in its config file."),
        )
        key_text = f" Key: <code>{_esc(flag.key)}</code>." if flag.key else ""
        parts.append(
            f'<article class="flag" title="{_esc(fix)}">'
            f"<h4>{_esc(title)}</h4>"
            f'<p class="flag-where"><strong>{_esc(server.name)}</strong> '
            f'<span class="pill">{_esc(server.client)}</span> '
            f"<code>{_esc(server.source)}</code>.{key_text}</p>"
            f"<p>{_esc(flag.message)}</p>"
            f"<p>{_esc(what)}</p>"
            f'<p class="flag-fix"><strong>What to do:</strong> {_esc(fix)}</p>'
            "</article>"
        )
    parts.append("</div></section>")
    return "".join(parts)


def _unused_section(
    unused: UnusedResult | None, cost: CostResult, card: CardResult
) -> str:
    parts = ['<section id="unused">' + _heading("Servers you may not use", "unused servers", "unused")]
    if unused is None:
        parts.append(
            "<p>Not assessed. Evidence reading is opt-in: re-run with "
            "<code>--include-transcripts</code> to read Claude Code "
            "transcripts, or <code>--evidence-dir</code> for other "
            "JSONL logs. Only tool names and call counts are extracted; "
            "transcript content is never stored or printed.</p></section>"
        )
        return "".join(parts)
    coverage = unused.evidence.coverage_dict() if unused.evidence else {}
    covered = coverage.get("covered_clients")
    covered_text = (
        "all clients (evidence dirs you vouched for)"
        if covered == "all"
        else ", ".join(covered or []) or "none"
    )
    window = coverage.get("window_days")
    parts.append(
        f"<p>Evidence: {coverage.get('files_scanned', 0)} transcript "
        f"file(s) scanned, {coverage.get('tool_calls_found', 0)} MCP "
        f"tool call(s) found, covering {_esc(covered_text)}"
        + (f", last {window} day(s) by file time" if window else "")
        + ". No evidence of use is not proof of no use.</p>"
    )
    if unused.status == "no_evidence_files":
        parts.append(
            "<p>No transcript files were found in the evidence sources, "
            "so use cannot be judged for any server.</p></section>"
        )
        return "".join(parts)
    cost_by_identity = {
        (entry.server.client, entry.server.name): entry for entry in cost.servers
    }
    used = [e for e in unused.servers if e["status"] == "used"]
    no_evidence = [e for e in unused.servers if e["status"] == "no_evidence"]
    no_coverage = [e for e in unused.servers if e["status"] == "no_coverage"]
    cannot = [e for e in unused.servers if e["status"] == "cannot_judge"]
    if used:
        max_calls = max(e["tool_calls"] or 0 for e in used)
        rows = []
        for entry in sorted(used, key=lambda e: (-(e["tool_calls"] or 0), e["name"])):
            width = _bar_width(entry["tool_calls"] or 0, max_calls)
            tools = ", ".join(
                f"{tool['name']} ({tool['calls']})" for tool in entry["tools_used"]
            )
            rows.append(
                '<li class="tool-row">'
                f'<span class="tool-name"><strong>{_esc(entry["name"])}</strong> '
                f'<span class="pill">{_esc(entry["client"])}</span></span>'
                f'<span class="bar-track"><span class="bar-fill bar-used" '
                f'style="width:{width}%"></span></span>'
                f'<span class="tool-cost">{entry["tool_calls"]} call(s), '
                f"{entry['distinct_tools']} tool(s)</span>"
                f'<span class="tool-detail">{_esc(tools)}</span></li>'
            )
        parts.append(f"<h3>Used</h3><ul class=\"tool-list\">{''.join(rows)}</ul>")
    if no_evidence:
        rows = []
        for entry in no_evidence:
            priced = cost_by_identity.get((entry["client"], entry["name"]))
            if priced is not None and priced.catalogue is not None:
                cost_text = (
                    f"catalogue {_fmt_range(priced.catalogue.to_dict())} tok"
                )
            else:
                cost_text = "cost unknown"
            rows.append(
                f"<li><strong>{_esc(entry['name'])}</strong> "
                f'<span class="pill">{_esc(entry["client"])}</span> '
                f"no calls in the evidence, {cost_text}. Disable it "
                "and see if anything breaks.</li>"
            )
        unused_card = card.data["unused"] or {}
        total = unused_card.get("no_evidence_catalogue_tokens")
        total_text = ""
        if total and total["servers_priced"]:
            total_text = (
                f"<p>Catalogue cost of priced no-evidence servers: "
                f"<strong>{_fmt_range(total)} tokens</strong>.</p>"
            )
        parts.append(
            f"<h3>No evidence of use</h3><ul>{''.join(rows)}</ul>{total_text}"
        )
    if no_coverage:
        names = ", ".join(
            f"{entry['name']} ({entry['client']})" for entry in no_coverage
        )
        parts.append(
            "<h3>No evidence coverage</h3><p>These servers belong to "
            "clients the evidence does not cover, so they are not "
            f"labeled unused: {_esc(names)}.</p>"
        )
    if cannot:
        names = ", ".join(
            f"{entry['name']} ({entry['client']})" for entry in cannot
        )
        parts.append(
            "<h3>Cannot judge</h3><p>Use cannot be judged for: "
            f"{_esc(names)}.</p>"
        )
    if unused.unconfigured_evidence:
        rows = "".join(
            f"<li><strong>{_esc(item['server'])}</strong>: "
            f"{item['tool_calls']} call(s) across "
            f"{item['distinct_tools']} tool(s), but no matching "
            "configured server was found.</li>"
            for item in unused.unconfigured_evidence
        )
        parts.append(
            "<h3>In evidence but not configured</h3>"
            f"<ul>{rows}</ul>"
        )
    parts.append("</section>")
    return "".join(parts)


def _drift_section(card: CardResult, diff: DiffResult | None) -> str:
    drift = card.data["drift"]
    parts = ['<section id="drift">' + _heading("Changes since your saved snapshot", "drift versus the lockfile", "drift")]
    if diff is None:
        parts.append(
            "<p>No lockfile exists yet, so drift was not judged. Run "
            "<code>toolledger snapshot</code> to record the current "
            "setup in a secret-free <code>toolledger.lock.json</code> "
            "you can commit. Later reports and <code>toolledger "
            "diff</code> then flag added or removed servers and tools, "
            "changed tool descriptions or schemas, and new risk flags. "
            "</p></section>"
        )
        return "".join(parts)
    if not diff.changes:
        parts.append(
            f"<p class=\"clean\">No drift versus "
            f"<code>{_esc(drift['against'])}</code>. The current setup "
            "matches the lockfile.</p>"
        )
    else:
        summary = drift["summary"]
        parts.append(
            f"<p>{summary['changes']} change(s) versus "
            f"<code>{_esc(drift['against'])}</code>: {summary['high']} "
            f"high, {summary['warning']} warning, {summary['info']} "
            "info. High-severity description and schema changes are "
            "the rug-pull warning: review what the tool now tells the "
            "model before trusting it.</p>"
        )
        for severity in ("high", "warning", "info"):
            changes = [c for c in diff.changes if c["severity"] == severity]
            if not changes:
                continue
            rows = []
            for change in changes:
                tool = (
                    f" tool <code>{_esc(change['tool'])}</code>"
                    if change.get("tool")
                    else ""
                )
                rows.append(
                    f"<li><strong>{_esc(change['server'])}</strong> "
                    f'<span class="pill">{_esc(change["client"])}</span>'
                    f"{tool} <span class=\"pill pill-{severity}\">"
                    f"{_esc(change['type'])}</span> "
                    f"{_esc(change['detail'])}</li>"
                )
            parts.append(
                f"<h3>{severity.capitalize()} severity</h3>"
                f"<ul>{''.join(rows)}</ul>"
            )
    if diff.cannot_judge:
        rows = "".join(
            f"<li><strong>{_esc(item['server'])}</strong> "
            f'<span class="pill">{_esc(item["client"])}</span> '
            f"{_esc(item['reason'])}</li>"
            for item in diff.cannot_judge
        )
        parts.append(f"<h3>Cannot judge tool drift</h3><ul>{rows}</ul>")
    deltas = [
        entry for entry in diff.cost_deltas
        if entry.get("catalogue") or entry.get("effective_turn_zero")
    ]
    if deltas:
        rows = []
        for entry in deltas:
            cells = [f"<td>{_esc(entry['client'])}</td>"]
            for key in ("catalogue", "effective_turn_zero"):
                value = entry.get(key)
                if value is None:
                    cells.append("<td>unknown</td>")
                else:
                    delta = value["delta"]
                    cells.append(
                        f"<td>{_fmt_range(value['old'])} to "
                        f"{_fmt_range(value['new'])} "
                        f"({_fmt_signed(delta['low'])} to "
                        f"{_fmt_signed(delta['high'])})</td>"
                    )
            rows.append(f"<tr>{''.join(cells)}</tr>")
        parts.append(
            "<h3>Cost deltas</h3>"
            '<div class="table-wrap"><table><thead><tr><th>Client</th>'
            "<th>Catalogue tokens</th><th>Effective tokens</th></tr>"
            f"</thead><tbody>{''.join(rows)}</tbody></table></div>"
        )
    parts.append("</section>")
    return "".join(parts)


def _grade_section(card: CardResult) -> str:
    data = card.data
    parts = ['<section id="grade">' + _heading("What to fix first", "deductions", "grade")]
    if data["grade"] is None:
        parts.append(
            "<p>No servers were found, so there is no grade to raise. "
            "If you expected servers, check that the client configs "
            "exist where toolledger looks, or pass <code>--config</code> "
            "explicitly.</p></section>"
        )
        return "".join(parts)
    deductions = sorted(
        data["deductions"], key=lambda item: (-item["points"], item["code"])
    )
    if not deductions:
        parts.append(
            '<p class="clean">No deductions. Nothing in the rubric is '
            "costing points right now.</p>"
        )
    else:
        maximum = max(item["points"] for item in deductions)
        rows = []
        for item in deductions:
            width = _bar_width(item["points"], maximum)
            fix = DEDUCTION_FIXES.get(item["code"], "Review this finding.")
            rows.append(
                f'<li class="deduction" title="{_esc(DEDUCTION_FIXES.get(item["code"], "Review this finding."))}">'
                f'<span class="deduction-points">-{item["points"]}</span>'
                '<span class="deduction-body">'
                f"<strong>{_esc(DEDUCTION_TITLES.get(item['code'], item['label']))}</strong>"
                f'<span class="deduction-label">{_esc(item["label"])}</span>'
                f'<span class="bar-track"><span class="bar-fill '
                f'bar-deduction" style="width:{width}%"></span></span>'
                f'<span class="deduction-fix">Recover up to '
                f"{item['points']} point(s): {_esc(fix)}</span>"
                "</span></li>"
            )
        parts.append(
            "<p>Deductions, largest first. Points are recoverable by "
            "fixing the item.</p>"
            f"<ol class=\"deductions\">{''.join(rows)}</ol>"
        )
    if data["provisional"]:
        reasons = "".join(
            f"<li>{_esc(reason)}</li>" for reason in data["provisional_reasons"]
        )
        parts.append(
            "<h3>Provisional cap</h3><p>The score is capped until the "
            "missing data below is supplied. Supplying it can raise "
            f"the cap before any fix is needed.</p><ul>{reasons}</ul>"
        )
    parts.append("</section>")
    return "".join(parts)


def _problems_section(scan: ScanResult, card: CardResult) -> str:
    problems = list(card.data["problems"])
    if not problems and not scan.errors:
        return ""
    items = "".join(f"<li>{_esc(problem)}</li>" for problem in problems)
    return (
        '<section id="problems"><h2>Problems</h2>'
        "<p>These did not stop the report, but they limit what it can "
        f"judge.</p><ul>{items}</ul></section>"
    )



GLOSSARY = [
    ("Token",
     "The unit AI models use to measure text. Roughly three quarters "
     "of a word. Tool descriptions are measured in tokens because "
     "they take space in the AI's working memory, called context."),
    ("Catalogue cost",
     "The size of every tool description added together, in full. "
     "This is the worst case if the app loads all of them."),
    ("Effective turn-zero cost",
     "What the app is expected to load at the very start of a chat, "
     "before your first message. Some apps load only short summaries "
     "first and fetch the full description when a tool is used. "
     "That saving is called deferral."),
    ("Drift",
     "Changes since your saved snapshot: a server or tool added, "
     "removed, or quietly rewritten. A changed tool description "
     "matters because the AI follows those words, so a silent "
     "change can change behavior."),
    ("Lockfile",
     "The saved snapshot file, toolledger.lock.json. It records "
     "your setup without any secret values, so it is safe to commit "
     "to git and compare against later."),
    ("Provisional grade",
     "Some checks could not run, for example because no snapshot "
     "exists yet, so the score is capped. Run the missing check and "
     "the cap lifts."),
    ("Auto-install runner",
     "A launcher such as npx -y that downloads the server code "
     "every time it starts. If the version is not pinned, the code "
     "can change without you noticing."),
    ("Plaintext secret",
     "A password or API key written directly in a config file, "
     "readable by anyone who can open the file. Move it to an "
     "environment variable or a secret store."),
    ("Probe",
     "Starting a server once, with your permission, just to ask it "
     "for its tool list. Nothing else is run."),
]


def _glossary_section() -> str:
    rows = "".join(
        f"<dt>{_esc(term)}</dt><dd>{_esc(definition)}</dd>"
        for term, definition in GLOSSARY
    )
    return (
        '<section id="words">' + _heading("Words used in this report", "glossary", "words")
        + "<p>Plain meanings for the technical terms above.</p>"
        f'<dl class="glossary">{rows}</dl></section>'
    )


_CSS = """
:root {
  --bg: #ffffff; --surface: #ffffff; --panel: #f6f8fa; --text: #1f2328;
  --muted: #59636e; --border: #d1d9e0; --accent: #0969da;
  --catalogue: #8c959f; --effective: #0969da; --server: #0969da;
  --tool: #57606a; --used: #1a7f37; --bad: #cf222e; --bad-bg: #ffebe9;
  --warn: #9a6700; --warn-bg: #fff8c5; --good: #1a7f37;
  --good-bg: #dafbe1; --pill-bg: #eff1f3; --track: #eaeef2;
  --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1117; --surface: #0d1117; --panel: #151b23; --text: #e6edf3;
    --muted: #9198a1; --border: #30363d; --accent: #4493f8;
    --catalogue: #6e7681; --effective: #4493f8; --server: #4493f8;
    --tool: #9198a1; --used: #3fb950; --bad: #f85149; --bad-bg: #2d1416;
    --warn: #d29922; --warn-bg: #2a2111; --good: #3fb950;
    --good-bg: #12261a; --pill-bg: #212830; --track: #212830;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--bg); color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica,
    Arial, sans-serif;
  font-size: 14px; line-height: 1.45;
}
main { max-width: 68rem; margin: 0 auto; padding: 1.25rem 1.25rem 2.5rem; }
section {
  border-top: 1px solid var(--border); padding: 1rem 0 1.25rem;
  margin-top: 0.5rem;
}
.hero { padding-bottom: 1.25rem; }
h1 { font-size: 1.45rem; margin: 0; font-weight: 650; }
h2 {
  font-size: 0.82rem; margin: 0 0 0.7rem; font-weight: 700;
  text-transform: uppercase; letter-spacing: 0.06em; color: var(--muted);
}
h3 { font-size: 0.98rem; margin: 1.1rem 0 0.45rem; font-weight: 650; }
h4 { margin: 0 0 0.3rem; font-size: 0.95rem; }
p { margin: 0.45rem 0; max-width: 52rem; }
.sub { color: var(--muted); margin: 0.2rem 0; }
.command-line {
  font-family: var(--mono); font-size: 0.85rem; color: var(--muted);
  margin: 0.35rem 0 0.1rem;
}
code {
  font-family: var(--mono); font-size: 0.88em; background: var(--panel);
  border: 1px solid var(--border); border-radius: 3px;
  padding: 0 0.25rem; overflow-wrap: anywhere;
}
a { color: var(--accent); }
.hero-main { display: flex; gap: 1.25rem; align-items: stretch; }
.grade-block {
  border: 1px solid var(--border); padding: 0.6rem 1rem 0.7rem;
  text-align: center; min-width: 7.5rem; background: var(--panel);
}
.grade-letter {
  font-family: var(--mono); font-size: 3rem; font-weight: 700;
  line-height: 1.05;
}
.grade-score { font-family: var(--mono); color: var(--muted); }
.grade-provisional {
  color: var(--warn); font-size: 0.8rem; text-transform: uppercase;
  letter-spacing: 0.05em; margin-top: 0.2rem;
}
.grade-line { font-weight: 650; margin-top: 0.45rem; }
.plain-summary { max-width: 44rem; margin-top: 0.5rem; }
.term { position: relative; cursor: help; border-bottom: 1px dotted var(--muted); }
.term-tech { color: var(--muted); font-weight: 400; text-transform: none; letter-spacing: normal; }
.term::after {
  content: attr(data-tip); position: absolute; left: 0; top: calc(100% + 6px);
  z-index: 20; width: max-content; max-width: 22rem; white-space: normal;
  background: var(--panel); color: var(--text); border: 1px solid var(--border);
  padding: 0.45rem 0.65rem; font-size: 0.82rem; font-weight: 400;
  text-transform: none; letter-spacing: normal; line-height: 1.4;
  opacity: 0; pointer-events: none; transition: opacity 0.12s ease-in;
}
.term:hover::after, .term:focus-visible::after { opacity: 1; }

.glossary dt { font-weight: 650; margin-top: 0.7rem; }
.glossary dd { margin: 0.15rem 0 0; color: var(--muted); max-width: 52rem; }
.provisional {
  border: 1px solid var(--warn); background: var(--warn-bg);
  padding: 0.6rem 0.9rem; margin-top: 1rem; max-width: 52rem;
}
.provisional ul { margin: 0.35rem 0 0; }
.stats {
  display: grid; gap: 0; margin-top: 1.1rem;
  border: 1px solid var(--border);
  grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr));
}
.stat {
  padding: 0.6rem 0.8rem; display: flex; flex-direction: column; gap: 0.05rem;
  border-right: 1px solid var(--border);
}
.stat:last-child { border-right: none; }
.stat-value {
  font-family: var(--mono); font-size: 1.15rem; font-weight: 650;
  overflow-wrap: anywhere;
}
.stat-label {
  color: var(--muted); font-size: 0.72rem; text-transform: uppercase;
  letter-spacing: 0.05em;
}
.stat-note { color: var(--muted); font-size: 0.82rem; }
.stat-bad .stat-value { color: var(--bad); }
.stat-good .stat-value { color: var(--good); }
.chart { width: 100%; height: auto; display: block; margin: 0.5rem 0; }
.chart-text { fill: var(--text); font-size: 12.5px; font-family: var(--mono); }
.chart-label { fill: var(--text); font-size: 13.5px; font-weight: 650; }
.chart-sub { fill: var(--muted); font-size: 11px; }
.bar-catalogue { fill: var(--catalogue); }
.bar-effective { fill: var(--effective); }
.bar-range { opacity: 0.35; }
.table-wrap { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; margin: 0.6rem 0; }
th, td {
  border-bottom: 1px solid var(--border); padding: 0.35rem 0.55rem;
  text-align: left; vertical-align: top;
}
th { color: var(--muted); font-weight: 600; font-size: 0.82rem; }
td:nth-child(n+3) { font-family: var(--mono); font-size: 0.9em; }
.tools-row {
  display: flex; gap: 0.5rem; flex-wrap: wrap; align-items: end;
  margin-bottom: 0.7rem;
}
.tools-row label {
  display: flex; flex-direction: column; gap: 0.2rem; font-weight: 600;
  flex: 1 1 16rem; font-size: 0.85rem;
}
.tools-row input, .tools-row button {
  font: inherit; color: var(--text); background: var(--surface);
  border: 1px solid var(--border); border-radius: 3px;
  padding: 0.35rem 0.6rem;
}
.tools-row button { cursor: pointer; background: var(--panel); }
details.server {
  border: 1px solid var(--border); padding: 0.55rem 0.8rem;
  margin-bottom: 0.45rem;
}
details.server summary {
  cursor: pointer; display: flex; flex-wrap: wrap; gap: 0.4rem 0.7rem;
  align-items: center;
}
details.server summary:focus-visible, button:focus-visible,
input:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.server-name {
  font-family: var(--mono); font-weight: 700; overflow-wrap: anywhere;
}
.server-meta { color: var(--muted); font-family: var(--mono); font-size: 0.88em; }
.server-track { flex: 1 1 10rem; }
.server-cost { font-family: var(--mono); font-size: 0.9em; }
.pill {
  background: var(--pill-bg); border: 1px solid var(--border);
  border-radius: 3px; padding: 0 0.4rem; font-size: 0.78rem;
  white-space: nowrap; color: var(--muted);
}
.pill-top { background: var(--warn-bg); color: var(--warn); font-weight: 650; }
.pill-high { background: var(--bad-bg); color: var(--bad); font-weight: 650; }
.pill-warning { background: var(--warn-bg); color: var(--warn); font-weight: 650; }
.bar-track {
  display: block; background: var(--track); height: 0.65rem;
  min-width: 4rem; overflow: hidden;
}
.bar-fill { display: block; height: 100%; }
.bar-server { background: var(--server); }
.bar-tool { background: var(--tool); }
.bar-used { background: var(--used); }
.bar-deduction { background: var(--bad); }
.tool-list { list-style: none; margin: 0.5rem 0 0.15rem; padding: 0; }
.tool-row {
  display: grid; gap: 0.3rem 0.75rem; align-items: center;
  grid-template-columns: minmax(11rem, 1.4fr) minmax(6rem, 2fr) auto;
  padding: 0.3rem 0; border-bottom: 1px solid var(--border);
}
.tool-row:last-child { border-bottom: none; }
.tool-name { font-family: var(--mono); font-size: 0.92em; overflow-wrap: anywhere; }
.tool-cost { font-family: var(--mono); font-size: 0.9em; white-space: nowrap; }
.tool-detail { grid-column: 1 / -1; color: var(--muted); font-size: 0.88rem;
  font-family: var(--mono); }
.unknown-box {
  border: 1px dashed var(--warn); padding: 0.4rem 0.9rem 0.8rem;
  margin-top: 0.9rem;
}
.flag {
  border: 1px solid var(--border); border-left: 3px solid var(--warn);
  padding: 0.65rem 0.9rem; margin-bottom: 0.55rem;
}
.flag-info .flag { border-left-color: var(--accent); }
.flag-where { color: var(--muted); }
.flag-fix { margin-bottom: 0; }
.clean {
  border: 1px solid var(--good); background: var(--good-bg);
  padding: 0.55rem 0.9rem; max-width: 52rem;
}
.deductions { list-style: none; margin: 0; padding: 0; }
.deduction {
  display: flex; gap: 1rem; padding: 0.55rem 0;
  border-bottom: 1px solid var(--border);
}
.deduction:last-child { border-bottom: none; }
.deduction-points {
  font-family: var(--mono); font-size: 1.25rem; font-weight: 700;
  color: var(--bad); min-width: 3rem; text-align: right;
}
.deduction-body { flex: 1; display: flex; flex-direction: column; gap: 0.3rem; }
.deduction-fix { color: var(--muted); }
.deduction-label { color: var(--muted); font-size: 0.85rem; }
footer {
  color: var(--muted); font-size: 0.85rem; border-top: 1px solid var(--border);
  padding-top: 0.8rem; margin-top: 0.5rem;
}
nav.tabs {
  margin: 1rem 0 0; display: flex; gap: 0.25rem; flex-wrap: wrap;
  border-bottom: 1px solid var(--border);
}
nav.tabs button {
  font: inherit; font-size: 0.92rem; cursor: pointer;
  color: var(--muted); background: none; border: none;
  border-bottom: 2px solid transparent; padding: 0.45rem 0.7rem;
  margin-bottom: -1px;
}
nav.tabs button:hover { color: var(--text); }
nav.tabs button[aria-selected="true"] {
  color: var(--text); font-weight: 650; border-bottom-color: var(--accent);
}
body.tabs-on section[hidden] { display: none; }
@media (max-width: 40rem) {
  main { padding: 1rem 0.8rem 2rem; }
  .hero-main { flex-direction: column; }
  .grade-block { align-self: flex-start; }
  .stat { border-bottom: 1px solid var(--border); }
  .tool-row { grid-template-columns: 1fr auto; }
  .tool-row .bar-track { grid-column: 1 / -1; order: 3; }
  .deduction-points { min-width: 2.3rem; font-size: 1.05rem; }
}
@media print {
  body { background: #ffffff; color: #000000; }
  section { break-inside: avoid; }
  nav.tabs, .tools-row { display: none; }
  section[hidden] { display: block !important; }
}
"""

_JS = """
(function () {
  var tabButtons = document.querySelectorAll("[data-tab]");
  var sections = document.querySelectorAll("main section[id]");
  function showTab(id) {
    document.body.classList.add("tabs-on");
    tabButtons.forEach(function (button) {
      button.setAttribute("aria-selected", button.getAttribute("data-tab") === id ? "true" : "false");
    });
    sections.forEach(function (section) {
      section.hidden = id !== "all" && section.id !== id && section.id !== "problems";
    });
    if (history.replaceState) { history.replaceState(null, "", "#" + id); }
  }
  tabButtons.forEach(function (button) {
    button.addEventListener("click", function () { showTab(button.getAttribute("data-tab")); });
  });
  var initial = (location.hash || "").replace("#", "");
  var known = ["all", "grade", "clients", "servers", "risk", "unused", "drift", "words"];
  showTab(known.indexOf(initial) === -1 ? "grade" : initial);
  var filter = document.getElementById("server-filter");
  var servers = document.querySelectorAll("[data-search]");
  if (filter) {
    filter.addEventListener("input", function () {
      var query = filter.value.trim().toLowerCase();
      servers.forEach(function (node) {
        var haystack = node.getAttribute("data-search") || "";
        node.style.display = haystack.indexOf(query) === -1 ? "none" : "";
      });
    });
  }
  function setOpen(open) {
    document.querySelectorAll("details.server").forEach(function (node) {
      if (node.style.display !== "none") { node.open = open; }
    });
  }
  var expand = document.getElementById("expand-all");
  var collapse = document.getElementById("collapse-all");
  if (expand) { expand.addEventListener("click", function () { setOpen(true); }); }
  if (collapse) { collapse.addEventListener("click", function () { setOpen(false); }); }
})();
"""


def render_report_html(
    scan: ScanResult,
    cost: CostResult,
    card: CardResult,
    unused: UnusedResult | None = None,
    diff: DiffResult | None = None,
) -> str:
    method = card.data["method"]
    deferral_as_of = method["deferral_model"]["as_of"]
    date_text = f" Date: {_esc(card.data['date'])}." if card.data.get("date") else ""
    body = "".join(
        [
            _header(scan, card),
            '<nav class="tabs" role="tablist" aria-label="Report sections">'
            '<button type="button" role="tab" data-tab="grade" aria-selected="true">What to fix first</button>'
            '<button type="button" role="tab" data-tab="clients" aria-selected="false">Space by app</button>'
            '<button type="button" role="tab" data-tab="servers" aria-selected="false">Servers and tools</button>'
            '<button type="button" role="tab" data-tab="risk" aria-selected="false">Safety</button>'
            '<button type="button" role="tab" data-tab="unused" aria-selected="false">Maybe unused</button>'
            '<button type="button" role="tab" data-tab="drift" aria-selected="false">Changes</button>'
            '<button type="button" role="tab" data-tab="words" aria-selected="false">Words used</button>'
            '<button type="button" role="tab" data-tab="all" aria-selected="false">All on one page</button></nav>',
            _grade_section(card),
            _client_chart(card),
            _server_section(cost, card),
            _risk_section(scan),
            _unused_section(unused, cost, card),
            _drift_section(card, diff),
            _problems_section(scan, card),
            _glossary_section(),
        ]
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'">
<title>toolledger report</title>
<style>{_CSS}</style>
</head>
<body>
<main>
{body}
<footer>
<p>Method: token counts are ranges, not exact counts. Each tool
definition is serialized as compact JSON of name, description, and
inputSchema, then divided by 4.5 chars per token for the low estimate
and 3.5 for the high estimate. Effective turn-zero cost uses the
client deferral model dated {_esc(deferral_as_of)}; clients change
turn-zero loading, so treat effective numbers as dated estimates.
The grade rubric is documented in docs/grading.md in the toolledger
repository.</p>
<p>Reads your configs, runs nothing, sends nothing. Generated by
toolledger {_esc(__version__)}, an MCP configuration ledger.{date_text}
This file is self-contained and needs no network to view.</p>
</footer>
</main>
<script>{_JS}</script>
</body>
</html>
"""


def report_summary_line(card: CardResult) -> str:
    # One-line terminal summary printed after the report is written.
    data = card.data
    summary = data["summary"]
    if data["grade"] is None:
        grade = "no grade (no servers)"
    else:
        grade = f"grade {data['grade']} ({data['score']}/100)"
        if data["provisional"]:
            grade += " provisional"
    tools = summary["known_tool_count"]
    tools_text = f"{tools} known tool(s)" if tools is not None else "tools unknown"
    drift = data["drift"]
    if drift["status"] == "drift":
        drift_text = f"drift: {drift['summary']['changes']} change(s)"
    elif drift["status"] == "no_drift":
        drift_text = "drift: none"
    elif drift["status"] == "cannot_judge":
        drift_text = "drift: cannot judge"
    else:
        drift_text = "drift: not judged"
    return (
        f"{grade}, {summary['servers']} server(s), {tools_text}, "
        f"{summary['plaintext_secrets']} plaintext secret(s), {drift_text}"
    )
