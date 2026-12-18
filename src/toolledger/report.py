"""Human-readable scan report. Safe to paste: no secret values, no usernames."""

from __future__ import annotations

from .models import ScanResult


def render_text(result: ScanResult) -> str:
    summary = result.summary()
    lines = [
        "toolledger scan",
        "Reads your configs, runs nothing, sends nothing.",
        "",
        (
            f"{summary['servers']} server(s) across "
            f"{summary['clients_with_servers']} client(s); "
            f"{summary['config_files_found']} of "
            f"{summary['config_files_checked']} config location(s) found; "
            f"{summary['warnings']} warning(s), "
            f"{summary['info_flags']} info flag(s)."
        ),
    ]
    if not result.servers:
        lines.extend(
            [
                "",
                "No MCP servers found in the locations checked.",
                "Run with --config PATH to scan a specific file.",
            ]
        )
    current_client = None
    for server in result.servers:
        if server.client != current_client:
            current_client = server.client
            lines.extend(["", current_client])
        endpoint = server.endpoint or "(no command or URL)"
        lines.append(f"  {server.name}  [{server.transport}]  {endpoint}")
        lines.append(f"    source: {server.source} ({server.scope})")
        if server.env_keys:
            lines.append(f"    env keys: {', '.join(server.env_keys)}")
        if server.header_keys:
            lines.append(f"    header keys: {', '.join(server.header_keys)}")
        for flag in server.risk_flags:
            marker = "!" if flag.severity == "warning" else "i"
            lines.append(f"    [{marker}] {flag.code}: {flag.message}")
    if result.errors:
        lines.extend(["", "Config problems"])
        for config in result.errors:
            lines.append(f"  [{config.status}] {config.path}: {config.error}")
    if summary["plaintext_secrets"]:
        lines.extend(
            [
                "",
                (
                    f"{summary['plaintext_secrets']} plaintext secret(s) flagged by "
                    "key name only. Values were not printed or stored."
                ),
            ]
        )
    return "\n".join(lines) + "\n"


def _fmt_range(tokens: dict | None) -> str:
    if tokens is None:
        return "unknown"
    return f"{tokens['low']:,}-{tokens['high']:,}"


def render_cost_text(result) -> str:
    summary = result.summary()
    lines = [
        "toolledger cost",
        "Estimated token cost of MCP tool definitions. Ranges, not exact counts.",
        "",
    ]
    if summary["servers_with_known_cost"]:
        lines.append(
            f"Catalogue cost {_fmt_range(summary['catalogue_tokens'])} tokens across "
            f"{summary['known_tool_count']} known tool(s) across client configs; "
            f"effective turn-zero cost {_fmt_range(summary['effective_turn_zero_tokens'])} tokens."
        )
    else:
        lines.append("No tool definitions available yet, so every cost is unknown.")
    if summary["servers_with_unknown_cost"]:
        lines.append(
            f"{summary['servers_with_unknown_cost']} of {summary['servers']} server(s) "
            "have unknown cost."
        )
    for client in result.client_totals():
        lines.extend(["", client["client"]])
        if client["catalogue_tokens"] is None:
            lines.append("  catalogue unknown; effective turn-zero unknown")
        else:
            lines.append(
                f"  catalogue {_fmt_range(client['catalogue_tokens'])} tokens; "
                f"effective turn-zero {_fmt_range(client['effective_turn_zero_tokens'])} "
                f"tokens ({client['deferral_mode']}); {client['tool_count']} tool(s)"
            )
        for entry in result.servers:
            if entry.server.client != client["client"]:
                continue
            if entry.known:
                lines.append(
                    f"  {entry.server.name}: catalogue "
                    f"{_fmt_range(entry.catalogue.to_dict())}, effective "
                    f"{_fmt_range(entry.effective.to_dict())} tokens, "
                    f"{len(entry.tools)} tool(s) [{entry.data_source}]"
                )
                for tool in entry.tools[:5]:
                    lines.append(
                        f"    {tool['name']}: {_fmt_range(tool['tokens'])} tokens"
                    )
                if len(entry.tools) > 5:
                    lines.append(f"    ... and {len(entry.tools) - 5} more tool(s)")
            else:
                lines.append(f"  {entry.server.name}: cost unknown")
            if entry.problem:
                lines.append(f"    problem: {entry.problem}")
    top = result.top_tools()
    if top:
        lines.extend(["", "Most expensive tools"])
        for tool in top:
            lines.append(
                f"  {tool['server']} / {tool['name']} ({tool['client']}): "
                f"{_fmt_range(tool['tokens'])} tokens"
            )
    if summary["servers_with_unknown_cost"]:
        lines.extend(
            [
                "",
                "Tool definitions are not in config files. To get numbers:",
                "  toolledger cost --probe            (asks before running each stdio server)",
                "  toolledger cost --tools-file PATH  (JSON tool definitions you supply)",
            ]
        )
    if result.problems:
        lines.extend(["", "Problems"])
        lines.extend(f"  {problem}" for problem in result.problems)
    lines.extend(
        [
            "",
            "Method: compact JSON of name, description, and inputSchema, divided by "
            "4.5 (low) to 3.5 (high) chars per token. Deferral assumptions are dated; "
            "see docs/cost-model.md.",
        ]
    )
    return "\n".join(lines) + "\n"


def render_unused_text(result) -> str:
    lines = [
        "toolledger unused",
        "Evidence-based, not proof: no evidence of use is not proof of no use.",
        "",
    ]
    if result.status == "no_evidence_source":
        lines.extend(
            [
                "Cannot judge: no evidence source was enabled, so no server is "
                "labeled unused.",
                "Opt in with --include-transcripts (Claude Code transcripts) or "
                "--evidence-dir PATH.",
            ]
        )
    elif result.evidence is not None:
        coverage = result.evidence.coverage_dict()
        covered = coverage["covered_clients"]
        covered_text = "all clients" if covered == "all" else ", ".join(covered)
        window = (
            f"last {coverage['window_days']} day(s)"
            if coverage["window_days"] is not None
            else "all available history"
        )
        lines.append(
            f"Evidence: {coverage['files_scanned']} transcript file(s), {window}, "
            f"covers {covered_text}; {coverage['tool_calls_found']} MCP tool call(s) found."
        )
    summary = result.summary()
    lines.append(
        f"{summary['used']} used, {summary['no_evidence']} with no evidence of use, "
        f"{summary['no_coverage']} with no evidence coverage, "
        f"{summary['cannot_judge']} cannot judge."
    )
    if result.no_evidence_cost is not None:
        cost = result.no_evidence_cost
        lines.append(
            f"Catalogue cost of no-evidence servers: "
            f"{_fmt_range(cost)} tokens across {cost['servers_priced']} priced "
            f"server(s); {cost['servers_without_tool_data']} without tool data."
        )
    current_client = None
    for entry in result.servers:
        if entry["client"] != current_client:
            current_client = entry["client"]
            lines.extend(["", current_client])
        if entry["status"] == "used":
            detail = (
                f"{entry['tool_calls']} call(s), {entry['distinct_tools']} tool(s)"
            )
        elif entry["status"] == "no_evidence":
            detail = "no evidence of use"
            if entry.get("catalogue_tokens"):
                detail += f", catalogue {_fmt_range(entry['catalogue_tokens'])} tokens"
        elif entry["status"] == "no_coverage":
            detail = "no evidence coverage for this client"
        else:
            detail = "cannot judge"
        lines.append(f"  {entry['name']}: {detail}")
    if result.unconfigured_evidence:
        lines.extend(["", "In evidence but not in scanned configs"])
        for item in result.unconfigured_evidence:
            lines.append(
                f"  {item['server']}: {item['tool_calls']} call(s), "
                f"{item['distinct_tools']} tool(s)"
            )
    if result.problems:
        lines.extend(["", "Problems"])
        lines.extend(f"  {problem}" for problem in result.problems)
    lines.extend(
        [
            "",
            "Only MCP tool names and counts were read. Transcript content was "
            "not stored or printed.",
        ]
    )
    return "\n".join(lines) + "\n"


def render_snapshot_text(summary: dict) -> str:
    lines = [
        "toolledger snapshot",
        "Secret-free lockfile: no secret values, no command arguments, no usernames.",
        "",
    ]
    status = summary["status"]
    if status == "unchanged":
        lines.append(f"{summary['output']} is unchanged; the setup matches the lockfile.")
    elif status == "created":
        lines.append(f"Wrote {summary['output']}.")
    else:
        lines.append(f"Updated {summary['output']}.")
    lines.append(
        f"{summary['servers']} server(s) across {summary['clients']} client(s); "
        f"tool data: {summary['tool_data']} "
        f"({summary['servers_with_tool_data']} of {summary['servers']} server(s) "
        "with tool definitions)."
    )
    if summary["tool_data"] == "none":
        lines.extend(
            [
                "This is a config-level snapshot: tool names and hashes are "
                "unknown, so tool-level drift cannot be judged from it.",
                "For tool-level drift, snapshot with --tools-file PATH or --probe.",
            ]
        )
    elif summary["tool_data"] == "partial":
        lines.append(
            "Some servers have no tool data; tool-level drift cannot be "
            "judged for those servers."
        )
    lines.append("The lockfile is safe to commit.")
    if summary["problems"]:
        lines.extend(["", "Problems"])
        lines.extend(f"  {problem}" for problem in summary["problems"])
    return "\n".join(lines) + "\n"


def render_diff_text(result) -> str:
    summary = result.summary()
    lines = [
        "toolledger diff",
        f"Comparing {result.current} against {result.against}.",
        "",
    ]
    if result.has_drift:
        lines.append(
            f"Drift detected: {summary['changes']} change(s) "
            f"({summary['high']} high, {summary['warning']} warning, "
            f"{summary['info']} info)."
        )
    elif result.cannot_judge:
        lines.append(
            "No config-level drift detected, but tool-level drift could "
            f"not be judged for {len(result.cannot_judge)} server(s)."
        )
    else:
        lines.append("No drift detected.")
    current_severity = None
    for change in result.changes:
        if change["severity"] != current_severity:
            current_severity = change["severity"]
            lines.extend(["", current_severity.capitalize()])
        where = f"{change['client']} / {change['server']}"
        if change.get("tool"):
            where += f" / {change['tool']}"
        lines.append(f"  [{change['type']}] {where}: {change['detail']}")
    if result.cannot_judge:
        lines.extend(["", "Cannot judge tool-level drift"])
        for item in result.cannot_judge:
            lines.append(f"  {item['client']} / {item['server']}: {item['reason']}")
        lines.append(
            "Supply tool data on both sides (--tools-file or --probe, and a "
            "snapshot taken the same way) to judge tool drift."
        )
    deltas = [
        entry for entry in result.cost_deltas if entry.get("catalogue") is not None
    ]
    if deltas:
        lines.extend(["", "Cost delta per client"])
        for entry in deltas:
            catalogue = entry["catalogue"]["delta"]
            effective = entry["effective_turn_zero"]["delta"]
            lines.append(
                f"  {entry['client']}: catalogue {catalogue['low']:+,} to "
                f"{catalogue['high']:+,} tokens; effective turn-zero "
                f"{effective['low']:+,} to {effective['high']:+,} tokens."
            )
    if result.problems:
        lines.extend(["", "Problems"])
        lines.extend(f"  {problem}" for problem in result.problems)
    return "\n".join(lines) + "\n"


def render_check_text(result) -> str:
    summary = result.summary()
    lines = [
        "toolledger check",
        "CI gates over the current setup and the lockfile. Gates fail closed "
        "on missing data unless --allow-unknown is passed.",
        "",
    ]
    for gate in result.gates:
        marker = {"pass": "PASS", "fail": "FAIL", "skipped": "SKIP"}[gate["status"]]
        lines.append(f"  [{marker}] {gate['name']}: {gate['reason']}")
    lines.append(
        f"\n{summary['pass']} passed, {summary['fail']} failed, "
        f"{summary['skipped']} skipped."
    )
    if result.problems:
        lines.extend(["", "Problems"])
        lines.extend(f"  {problem}" for problem in result.problems)
    return "\n".join(lines) + "\n"
