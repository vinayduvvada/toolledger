"""Command line interface. Exit codes: 0 ok, 1 problems, 2 usage."""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import tempfile
import webbrowser
from pathlib import Path

from . import __version__
from .check import (
    CONFIG_FILE_NAME,
    CheckConfigError,
    CheckSettings,
    load_check_config,
    run_check,
)
from .card import (
    build_card,
    render_badge_svg,
    render_card_html,
    render_card_markdown,
    render_card_svg,
    render_card_terminal,
)
from .cost import build_cost
from .dashboard import render_report_html, report_summary_line
from .diff import compute_diff
from .lockfile import (
    DEFAULT_LOCKFILE_NAME,
    LockfileError,
    build_snapshot,
    load_lockfile,
    write_lockfile,
)
from .probe import ProbeResult, ask_consent, probe_server
from .report import (
    render_check_text,
    render_cost_text,
    render_diff_text,
    render_snapshot_text,
    render_text,
    render_unused_text,
)
from .scan import run_scan
from .toolsfile import load_tools_files
from .unused import build_unused, collect_evidence

EXIT_OK = 0
EXIT_PROBLEMS = 1


def _add_discovery_options(
    parser: argparse.ArgumentParser, include_json: bool = True
) -> None:
    parser.add_argument(
        "--config",
        action="append",
        default=[],
        metavar="PATH",
        help="Use only this config file. Repeatable. Replaces discovery.",
    )
    parser.add_argument(
        "--home",
        metavar="PATH",
        help="Home directory to search instead of your real home. Mainly for tests.",
    )
    parser.add_argument(
        "--project-dir",
        metavar="PATH",
        help="Project directory for .mcp.json, .cursor, and .vscode configs. Defaults to the current directory.",
    )
    if include_json:
        parser.add_argument(
            "--json", action="store_true", help="Print machine-readable JSON."
        )



def _add_tool_source_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--tools-file",
        action="append",
        default=[],
        metavar="PATH",
        help="JSON file with tool definitions. Repeatable. See README for formats.",
    )
    parser.add_argument(
        "--server",
        metavar="NAME",
        help="Server name that raw tools/list files belong to.",
    )
    parser.add_argument(
        "--probe",
        action="store_true",
        help="Opt in to running stdio servers once to list their tools. Asks first.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip per-server probe consent prompts. Only valid with --probe.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        metavar="SECONDS",
        help="Per-server probe timeout in seconds. Default 10.",
    )


def _add_evidence_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--include-transcripts",
        action="store_true",
        help="Read Claude Code transcripts under ~/.claude/projects.",
    )
    parser.add_argument(
        "--evidence-dir",
        action="append",
        default=[],
        metavar="PATH",
        help="Directory of JSONL transcripts to use as evidence. Repeatable.",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=None,
        metavar="N",
        help="Only consider transcript files modified in the last N days.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="toolledger",
        description=(
            "toolledger is an MCP configuration ledger: see what your MCP "
            "setup costs in each client, which servers you never use, and "
            "what changed behind your back. Reads your configs, runs "
            "nothing, sends nothing."
        ),
    )
    parser.add_argument("--version", action="version", version=f"toolledger {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="command")

    scan = subparsers.add_parser(
        "scan",
        help="Discover MCP servers across clients, read-only, with risk flags.",
        description=(
            "Discover MCP config files for Claude Code, Claude Desktop, Cursor, "
            "VS Code, Codex, and Windsurf, and list every configured server with "
            "its transport, command name or URL host, and risk flags. Secret "
            "values are never printed; likely plaintext secrets are flagged by "
            "file, key name, type, and length class only. Exit code 1 means at "
            "least one config file could not be parsed; the rest still scanned."
        ),
    )
    _add_discovery_options(scan)

    cost = subparsers.add_parser(
        "cost",
        help="Estimate per-server and per-tool token cost per client, as ranges.",
        description=(
            "Estimate the token cost of MCP tool definitions: catalogue cost "
            "and effective turn-zero cost per client, reported as ranges with "
            "the method named. Tool definitions are not in config files, so "
            "supply them with --tools-file or opt into --probe, which asks "
            "before running each stdio server. Without either, costs are "
            "reported as unknown; nothing is invented."
        ),
    )
    _add_discovery_options(cost)
    cost.add_argument(
        "--tools-file",
        action="append",
        default=[],
        metavar="PATH",
        help="JSON file with tool definitions. Repeatable. See README for formats.",
    )
    cost.add_argument(
        "--server",
        metavar="NAME",
        help="Server name that raw tools/list files belong to.",
    )
    cost.add_argument(
        "--probe",
        action="store_true",
        help="Opt in to running stdio servers once to list their tools. Asks first.",
    )
    cost.add_argument(
        "--yes",
        action="store_true",
        help="Skip per-server probe consent prompts. Only valid with --probe.",
    )
    cost.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        metavar="SECONDS",
        help="Per-server probe timeout in seconds. Default 10.",
    )

    unused = subparsers.add_parser(
        "unused",
        help="List servers with no evidence of use in logs you opt into.",
        description=(
            "Report which configured servers show evidence of use in local "
            "transcripts you explicitly opt into reading. Only MCP tool "
            "names and counts are extracted; transcript content is never "
            "stored or printed. No evidence of use is not proof of no use. "
            "Without an evidence source, nothing is labeled unused."
        ),
    )
    _add_discovery_options(unused)
    _add_evidence_options(unused)
    unused.add_argument(
        "--tools-file",
        action="append",
        default=[],
        metavar="PATH",
        help="JSON tool definitions, to price no-evidence servers. Repeatable.",
    )
    unused.add_argument(
        "--server",
        metavar="NAME",
        help="Server name that raw tools/list files belong to.",
    )


    snapshot = subparsers.add_parser(
        "snapshot",
        help="Write a secret-free lockfile of servers, tools, and hashes.",
        description=(
            "Write a deterministic, secret-free lockfile (default "
            "toolledger.lock.json) recording each server, its transport, "
            "command name or URL host, env and header key names, risk flags, "
            "and, when tool definitions are supplied with --tools-file or "
            "--probe, each tool name with description and schema hashes and "
            "a token cost range. Without tool data the snapshot is "
            "config-level only and says so. Safe to commit; re-snapshotting "
            "an unchanged setup produces an identical file."
        ),
    )
    _add_discovery_options(snapshot)
    _add_tool_source_options(snapshot)
    snapshot.add_argument(
        "--output",
        default=DEFAULT_LOCKFILE_NAME,
        metavar="PATH",
        help="Lockfile path to write. Default toolledger.lock.json.",
    )

    diff = subparsers.add_parser(
        "diff",
        help="Compare the current setup against the lockfile and flag drift.",
        description=(
            "Compare the current setup against a lockfile and report drift: "
            "servers and tools added or removed, tool description or schema "
            "changes (the rug-pull and tool-poisoning early warning), "
            "endpoint changes, key name changes, risk flags appearing or "
            "clearing, and cost deltas per client. With --current-file, two "
            "lockfiles are compared and no configs are read. Exit code 1 "
            "means drift was found."
        ),
    )
    _add_discovery_options(diff)
    _add_tool_source_options(diff)
    diff.add_argument(
        "--against",
        default=DEFAULT_LOCKFILE_NAME,
        metavar="PATH",
        help="Lockfile to compare against. Default toolledger.lock.json.",
    )
    diff.add_argument(
        "--current-file",
        metavar="PATH",
        help="Compare --against with this lockfile instead of the current setup.",
    )

    check = subparsers.add_parser(
        "check",
        help="CI gates: cost limits, growth, drift, and plaintext secrets.",
        description=(
            "Run CI gates over the current setup: cost limits per client, "
            "catalogue growth versus the lockfile, unreviewed drift, and "
            "plaintext secrets. Gates fail closed when they cannot be "
            "evaluated, unless --allow-unknown is passed. With no gates "
            "specified, the plaintext-secret gate runs, plus the drift gate "
            "when a lockfile exists. Settings can live in a [check] table "
            "in toolledger.toml; flags override the file."
        ),
    )
    _add_discovery_options(check)
    _add_tool_source_options(check)
    check.add_argument(
        "--max-effective-tokens", type=int, default=None, metavar="N",
        help="Fail if a client's effective turn-zero high estimate exceeds N.",
    )
    check.add_argument(
        "--max-catalogue-tokens", type=int, default=None, metavar="N",
        help="Fail if a client's catalogue high estimate exceeds N.",
    )
    check.add_argument(
        "--max-growth-percent", type=float, default=None, metavar="P",
        help="Fail if a client's catalogue cost grew more than P percent versus the lockfile.",
    )
    check.add_argument(
        "--fail-on-drift", action=argparse.BooleanOptionalAction, default=None,
        help="Fail on any drift versus the lockfile.",
    )
    check.add_argument(
        "--fail-on-plaintext-secrets",
        action=argparse.BooleanOptionalAction, default=None,
        help="Fail if any plaintext secret is flagged in config files.",
    )
    check.add_argument(
        "--allow-unknown", action=argparse.BooleanOptionalAction, default=None,
        help="Report gates that cannot be evaluated as skipped instead of failing.",
    )
    check.add_argument(
        "--lockfile", default=None, metavar="PATH",
        help="Lockfile for drift and growth gates. Default toolledger.lock.json.",
    )
    check.add_argument(
        "--config-file", default=None, metavar="PATH",
        help="Check settings file. Default toolledger.toml in the current directory, if present.",
    )

    card = subparsers.add_parser(
        "card",
        help="Score card with grade, cost, unused, risk, and drift status.",
        description=(
            "Combine scan, cost, unused evidence, and drift into one "
            "score card with a transparent A to F grade (see "
            "docs/grading.md). Missing data never inflates the grade: "
            "when cost or drift cannot be judged, the card is labeled "
            "provisional and the score is capped. Formats: terminal "
            "(default), markdown for pull request comments, a single "
            "self-contained HTML file, and a standalone SVG. --badge "
            "also writes a locally generated shields-style SVG badge."
        ),
    )
    _add_discovery_options(card)
    _add_tool_source_options(card)
    _add_evidence_options(card)
    card.add_argument(
        "--against",
        default=None,
        metavar="PATH",
        help="Lockfile for drift status. Default toolledger.lock.json "
        "when it exists; an explicitly named missing lockfile is an error.",
    )
    card.add_argument(
        "--format",
        choices=("terminal", "markdown", "html", "svg"),
        default=None,
        help="Card format. Default terminal. Cannot combine with --json.",
    )
    card.add_argument(
        "--output",
        metavar="PATH",
        help="Write the card to this file atomically instead of stdout.",
    )
    card.add_argument(
        "--badge",
        metavar="PATH",
        help="Also write a shields-style SVG badge to this path.",
    )
    card.add_argument(
        "--date",
        metavar="YYYY-MM-DD",
        help="Date to show on the card. Omitted by default so output "
        "is deterministic.",
    )

    report = subparsers.add_parser(
        "report",
        help="Write a visual HTML dashboard report you can open in a browser.",
        description=(
            "Generate one self-contained HTML dashboard file (default "
            "toolledger-report.html) visualizing the whole setup: grade "
            "dial with deductions ordered by points recoverable, "
            "catalogue versus effective turn-zero cost per client as "
            "charts, per-server and per-tool cost bars, risk flags with "
            "plain-language fixes, unused-server evidence, and drift "
            "versus the lockfile. Inline CSS and SVG only, no external "
            "resources, readable with JavaScript disabled, light and "
            "dark mode. Same inputs as card; secret values never appear."
        ),
    )
    _add_discovery_options(report, include_json=False)
    _add_tool_source_options(report)
    _add_evidence_options(report)
    report.add_argument(
        "--against",
        default=None,
        metavar="PATH",
        help="Lockfile for drift status. Default toolledger.lock.json "
        "when it exists; an explicitly named missing lockfile is an error.",
    )
    report.add_argument(
        "--output",
        default="toolledger-report.html",
        metavar="PATH",
        help="Report file to write atomically. Default toolledger-report.html.",
    )
    report.add_argument(
        "--open",
        action="store_true",
        help="Open the written report in your default browser.",
    )
    report.add_argument(
        "--date",
        metavar="YYYY-MM-DD",
        help="Date to show on the report. Omitted by default so output "
        "is deterministic.",
    )
    return parser


def _resolve_scan(parser, args):
    home = Path(args.home).expanduser() if args.home else Path.home()
    project_dir = (
        Path(args.project_dir).expanduser() if args.project_dir else Path.cwd()
    )
    if args.home and not home.is_dir():
        parser.error(f"--home is not a directory: {args.home}")
    if args.project_dir and not project_dir.is_dir():
        parser.error(f"--project-dir is not a directory: {args.project_dir}")
    explicit = [Path(path).expanduser() for path in args.config]
    return home, project_dir, run_scan(home, project_dir, explicit)


def _resolve_tools(parser, args, scan) -> tuple[dict[str, list[dict]], list[str]]:
    # Matches raw tools/list data to a server name, honestly or not at all.
    paths = [Path(path).expanduser() for path in args.tools_file]
    if not paths:
        if args.server:
            parser.error("--server needs at least one --tools-file")
        return {}, []
    loaded, problems = load_tools_files(paths)
    raw_tools = loaded.pop(None, None)
    tools_by_server = {name: tools for name, tools in loaded.items() if name is not None}
    if raw_tools is not None:
        if args.server:
            existing = tools_by_server.setdefault(args.server, [])
            known = {tool["name"] for tool in existing}
            existing.extend(tool for tool in raw_tools if tool["name"] not in known)
        else:
            names = sorted({server.name for server in scan.servers})
            if len(names) == 1:
                tools_by_server.setdefault(names[0], raw_tools)
            else:
                problems.append(
                    "A tools file holds a raw tools/list result with no server "
                    "name, and more than one server is configured; pass "
                    "--server NAME to say which server it belongs to. "
                    "Those tools were not priced."
                )
    return tools_by_server, problems


def _terminal_input(prompt: str) -> str:
    # Prompts go to stderr so --json stdout stays machine-readable.
    print(prompt, end="", file=sys.stderr, flush=True)
    line = sys.stdin.readline()
    if not line:
        raise EOFError
    return line


def _run_probes(args, scan, input_fn) -> dict[int, ProbeResult]:
    results: dict[int, ProbeResult] = {}
    for index, server in enumerate(scan.servers):
        if server.launch.disabled:
            results[index] = ProbeResult(
                "skipped_disabled", error="Server is disabled; not probed."
            )
            continue
        if server.transport != "stdio" or not server.launch.command:
            results[index] = probe_server(server, timeout=args.timeout)
            continue
        if not args.yes and not ask_consent(server, input_fn, sys.stderr):
            results[index] = ProbeResult("declined")
            continue
        results[index] = probe_server(server, timeout=args.timeout)
    return results



def _validate_tool_source(parser, args) -> None:
    if args.yes and not args.probe:
        parser.error("--yes is only valid together with --probe")
    if args.timeout <= 0:
        parser.error("--timeout must be greater than zero")


def _current_snapshot(parser, args, scan, input_fn):
    # Builds the current setup as a lockfile-shaped snapshot.
    _validate_tool_source(parser, args)
    tools_by_server, problems = _resolve_tools(parser, args, scan)
    probe_results = {}
    if args.probe:
        probe_results = _run_probes(args, scan, input_fn or _terminal_input)
    snapshot, problems = build_snapshot(
        scan, tools_by_server, probe_results=probe_results, problems=problems
    )
    for config in scan.errors:
        problems.append(f"Config problem in {config.path}: {config.error}")
    return snapshot, problems


def _lockfile_error(exc: LockfileError) -> int:
    print(f"toolledger: {exc}", file=sys.stderr)
    return 2



def _write_atomic(path: Path, text: str, mode: int = 0o600) -> None:
    # Writes via a temp file in the same directory, then renames.
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=path.name + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(temp_name, mode)
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _assemble_card(parser, args, scan, home, input_fn):
    # Shared scan, cost, unused, drift, and grade assembly for card and report.
    # Returns (card, cost, unused, diff), or an exit code on lockfile error.
    if args.days is not None and args.days <= 0:
        parser.error("--days must be greater than zero")
    if args.date is not None:
        try:
            datetime.date.fromisoformat(args.date)
        except ValueError:
            parser.error("--date must be a valid YYYY-MM-DD date")
    _validate_tool_source(parser, args)
    tools_by_server, problems = _resolve_tools(parser, args, scan)
    probe_results = {}
    if args.probe:
        probe_results = _run_probes(args, scan, input_fn or _terminal_input)
    cost = build_cost(
        scan,
        tools_by_server,
        probe_results=probe_results,
        problems=problems,
        has_data_source=bool(args.tools_file or args.probe),
    )
    unused = None
    if args.include_transcripts or args.evidence_dir:
        evidence = collect_evidence(
            home,
            include_transcripts=args.include_transcripts,
            evidence_dirs=[Path(path).expanduser() for path in args.evidence_dir],
            days=args.days,
        )
        unused = build_unused(scan, evidence, tools_by_server=tools_by_server)
        problems = problems + unused.problems
    snapshot, snapshot_problems = build_snapshot(
        scan,
        tools_by_server,
        probe_results=probe_results,
        problems=[],
    )
    problems = problems + snapshot_problems
    for config in scan.errors:
        problems.append(f"Config problem in {config.path}: {config.error}")
    lockfile_path = Path(args.against or DEFAULT_LOCKFILE_NAME).expanduser()
    diff = None
    if args.against or lockfile_path.is_file():
        try:
            old = load_lockfile(lockfile_path)
        except LockfileError as exc:
            return _lockfile_error(exc)
        diff = compute_diff(
            old,
            snapshot,
            against=lockfile_path.name,
            current="current setup",
        )
    card = build_card(
        scan,
        cost,
        unused=unused,
        diff=diff,
        lockfile_name=lockfile_path.name,
        problems=problems,
        date=args.date,
    )
    return card, cost, unused, diff


def main(argv: list[str] | None = None, input_fn=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return EXIT_OK
    if args.command == "diff" and args.current_file:
        if (
            args.config or args.home or args.project_dir or args.tools_file
            or args.server or args.probe or args.yes
        ):
            parser.error(
                "--current-file compares two lockfiles; do not combine it "
                "with config discovery or tool-source options"
            )
        try:
            old = load_lockfile(Path(args.against).expanduser())
            new = load_lockfile(Path(args.current_file).expanduser())
        except LockfileError as exc:
            return _lockfile_error(exc)
        result = compute_diff(
            old, new,
            against=Path(args.against).name,
            current=Path(args.current_file).name,
        )
        if args.json:
            print(json.dumps(result.to_dict(), indent=2))
        else:
            print(render_diff_text(result), end="")
        return EXIT_PROBLEMS if result.has_drift else EXIT_OK

    home, _project_dir, scan = _resolve_scan(parser, args)

    if args.command == "scan":
        if args.json:
            print(json.dumps(scan.to_dict(), indent=2))
        else:
            print(render_text(scan), end="")
        return EXIT_PROBLEMS if scan.errors else EXIT_OK

    if args.command == "cost":
        if args.yes and not args.probe:
            parser.error("--yes is only valid together with --probe")
        if args.timeout <= 0:
            parser.error("--timeout must be greater than zero")
        tools_by_server, problems = _resolve_tools(parser, args, scan)
        probe_results = {}
        if args.probe:
            probe_results = _run_probes(args, scan, input_fn or _terminal_input)
        result = build_cost(
            scan,
            tools_by_server,
            probe_results=probe_results,
            problems=problems,
            has_data_source=bool(args.tools_file or args.probe),
        )
        if args.json:
            print(json.dumps(result.to_dict(), indent=2))
        else:
            print(render_cost_text(result), end="")
        probe_problems = any(probe.is_problem for probe in probe_results.values())
        if scan.errors or result.problems or probe_problems:
            return EXIT_PROBLEMS
        return EXIT_OK

    if args.command == "unused":
        if args.days is not None and args.days <= 0:
            parser.error("--days must be greater than zero")
        tools_by_server, problems = _resolve_tools(parser, args, scan)
        evidence = None
        if args.include_transcripts or args.evidence_dir:
            evidence = collect_evidence(
                home,
                include_transcripts=args.include_transcripts,
                evidence_dirs=[Path(path).expanduser() for path in args.evidence_dir],
                days=args.days,
            )
        result = build_unused(
            scan, evidence, tools_by_server=tools_by_server, problems=problems
        )
        if args.json:
            print(json.dumps(result.to_dict(), indent=2))
        else:
            print(render_unused_text(result), end="")
        if scan.errors or result.problems:
            return EXIT_PROBLEMS
        return EXIT_OK


    if args.command == "snapshot":
        snapshot, problems = _current_snapshot(parser, args, scan, input_fn)
        output = Path(args.output).expanduser()
        try:
            status = write_lockfile(output, snapshot)
        except OSError as exc:
            print(
                f"toolledger snapshot: cannot write {args.output}: "
                f"{exc.strerror or exc}.",
                file=sys.stderr,
            )
            return EXIT_PROBLEMS
        summary = {
            "schema_version": 1,
            "command": "snapshot",
            "status": status,
            "output": args.output,
            "tool_data": snapshot["tool_data"],
            "servers": len(snapshot["servers"]),
            "clients": len(snapshot["clients"]),
            "servers_with_tool_data": sum(
                1 for entry in snapshot["servers"] if entry["tools"] is not None
            ),
            "problems": problems,
        }
        if args.json:
            print(json.dumps(summary, indent=2))
        else:
            print(render_snapshot_text(summary), end="")
        return EXIT_PROBLEMS if problems else EXIT_OK

    if args.command == "diff":
        try:
            old = load_lockfile(Path(args.against).expanduser())
        except LockfileError as exc:
            return _lockfile_error(exc)
        snapshot, problems = _current_snapshot(parser, args, scan, input_fn)
        result = compute_diff(
            old, snapshot, problems=problems,
            against=Path(args.against).name, current="current setup",
        )
        if args.json:
            print(json.dumps(result.to_dict(), indent=2))
        else:
            print(render_diff_text(result), end="")
        return EXIT_PROBLEMS if (result.has_drift or problems) else EXIT_OK

    if args.command == "check":
        for flag in ("max_effective_tokens", "max_catalogue_tokens", "max_growth_percent"):
            value = getattr(args, flag)
            if value is not None and value < 0:
                parser.error(f"--{flag.replace('_', '-')} must not be negative")
        config_path = None
        if args.config_file:
            config_path = Path(args.config_file).expanduser()
            if not config_path.is_file():
                parser.error(f"--config-file does not exist: {args.config_file}")
        elif (Path.cwd() / CONFIG_FILE_NAME).is_file():
            config_path = Path.cwd() / CONFIG_FILE_NAME
        file_values = {}
        if config_path is not None:
            try:
                file_values = load_check_config(config_path)
            except CheckConfigError as exc:
                print(f"toolledger: {exc}", file=sys.stderr)
                return 2
        settings = CheckSettings(
            config_file=config_path.name if config_path else None,
        )
        for key, value in file_values.items():
            setattr(settings, key, value)
        for key in (
            "max_effective_tokens", "max_catalogue_tokens", "max_growth_percent",
            "fail_on_drift", "fail_on_plaintext_secrets", "allow_unknown",
            "lockfile",
        ):
            value = getattr(args, key)
            if value is not None:
                setattr(settings, key, value)
        lockfile_path = Path(settings.lockfile or DEFAULT_LOCKFILE_NAME).expanduser()
        snapshot, problems = _current_snapshot(parser, args, scan, input_fn)
        try:
            result = run_check(settings, snapshot, lockfile_path, problems=problems)
        except LockfileError as exc:
            return _lockfile_error(exc)
        if args.json:
            print(json.dumps(result.to_dict(), indent=2))
        else:
            print(render_check_text(result), end="")
        return EXIT_PROBLEMS if (result.failed or result.problems) else EXIT_OK


    if args.command == "card":
        if args.json and args.format:
            parser.error("--json cannot be combined with --format")
        assembled = _assemble_card(parser, args, scan, home, input_fn)
        if isinstance(assembled, int):
            return assembled
        result = assembled[0]
        if args.json:
            text = json.dumps(result.to_dict(), indent=2) + "\n"
        elif args.format == "markdown":
            text = render_card_markdown(result)
        elif args.format == "html":
            text = render_card_html(result)
        elif args.format == "svg":
            text = render_card_svg(result)
        else:
            use_color = (
                not args.output
                and sys.stdout.isatty()
                and "NO_COLOR" not in os.environ
                and os.environ.get("TERM") != "dumb"
            )
            text = render_card_terminal(result, color=use_color)
        try:
            if args.output:
                _write_atomic(Path(args.output).expanduser(), text)
            else:
                print(text, end="")
            if args.badge:
                _write_atomic(
                    Path(args.badge).expanduser(),
                    render_badge_svg(result),
                    mode=0o644,
                )
        except OSError as exc:
            print(
                f"toolledger card: cannot write output: "
                f"{exc.strerror or exc}.",
                file=sys.stderr,
            )
            return EXIT_PROBLEMS
        return EXIT_PROBLEMS if result.has_problems else EXIT_OK


    if args.command == "report":
        assembled = _assemble_card(parser, args, scan, home, input_fn)
        if isinstance(assembled, int):
            return assembled
        result, cost, unused, diff = assembled
        output = Path(args.output).expanduser()
        try:
            _write_atomic(
                output,
                render_report_html(scan, cost, result, unused=unused, diff=diff),
                mode=0o644,
            )
        except OSError as exc:
            print(
                f"toolledger report: cannot write {args.output}: "
                f"{exc.strerror or exc}.",
                file=sys.stderr,
            )
            return EXIT_PROBLEMS
        print(f"Wrote {args.output} ({report_summary_line(result)})")
        if args.open:
            opened = webbrowser.open(output.resolve().as_uri())
            if not opened:
                print(
                    "toolledger report: could not open a browser; "
                    f"open {args.output} manually.",
                    file=sys.stderr,
                )
        return EXIT_PROBLEMS if result.has_problems else EXIT_OK

    parser.print_help()
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
