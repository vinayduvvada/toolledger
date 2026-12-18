import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import PLANTED_SECRET, write_json, write_text

import toolledger.cli as cli
from toolledger.card import build_card
from toolledger.cli import main
from toolledger.cost import build_cost
from toolledger.dashboard import render_report_html, report_summary_line
from toolledger.diff import compute_diff
from toolledger.lockfile import build_snapshot
from toolledger.models import RiskFlag, ScanResult, ServerRecord
from toolledger.unused import Evidence, build_unused


def run_cli(argv, cwd=None):
    stdout = io.StringIO()
    stderr = io.StringIO()
    old_cwd = Path.cwd()
    try:
        if cwd is not None:
            os.chdir(cwd)
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(argv)
    finally:
        os.chdir(old_cwd)
    return code, stdout.getvalue(), stderr.getvalue()


def server(name="files", client="Claude Code", flags=None, endpoint="node"):
    return ServerRecord(
        client=client,
        name=name,
        transport="stdio",
        endpoint=endpoint,
        source="~/.claude.json",
        risk_flags=flags or [],
    )


def tool(name="read_file", description="Read a file from disk."):
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
        },
    }


def report_for(servers, tools=None, diff="none", unused=None):
    scan = ScanResult(servers=servers)
    cost = build_cost(scan, tools or {})
    diff_result = None
    if diff == "clean":
        snapshot, _ = build_snapshot(scan, tools or {})
        diff_result = compute_diff(snapshot, snapshot)
    card = build_card(
        scan, cost, unused=unused, diff=diff_result,
        lockfile_name="toolledger.lock.json",
    )
    return render_report_html(scan, cost, card, unused=unused, diff=diff_result), card


class ReportRenderTests(unittest.TestCase):
    def test_sections_and_headline_present(self):
        flag = RiskFlag("plaintext_secret", "warning", "msg", key="API_KEY")
        html, card = report_for(
            [server(flags=[flag]), server("weather", client="Cursor")],
            {"files": [tool(), tool("write_file", "Write a file. " * 20)]},
        )
        for section in (
            "What to fix first", "How much space tools take in each app",
            "Each server and its tools", "Safety warnings", "Servers you may not use",
            "Changes since your saved snapshot",
        ):
            self.assertIn(section, html)
        self.assertIn("grade-block", html)
        self.assertIn("keys in plain text", html)
        self.assertIn("In plain words:", html)
        self.assertIn("Words used in this report", html)
        self.assertIn("data-tip=", html)
        self.assertIn("(deductions)", html)
        self.assertIn("(plaintext secrets)", html)
        self.assertIn("$ toolledger report", html)
        self.assertIn("Reads your configs, runs nothing, sends nothing", html)
        self.assertIn("deferral model dated 2026-12-17", html)

    def test_deductions_ordered_by_points(self):
        flag = RiskFlag("plaintext_secret", "warning", "msg", key="API_KEY")
        info = RiskFlag("auto_install_runner", "info", "msg")
        html, _card = report_for(
            [server(flags=[flag, info])], {"files": [tool()]}, diff="clean"
        )
        self.assertLess(html.index("-25"), html.index("-1</span>"))
        self.assertIn("Recover up to 25 point(s)", html)

    def test_client_chart_values_and_unknown(self):
        servers = [
            server("files", client="Claude Desktop"),
            server("weather", client="Cursor", endpoint="weather.example.com"),
        ]
        tools = {"files": [tool(description="Read. " * 200)]}
        scan = ScanResult(servers=servers)
        cost = build_cost(scan, tools)
        card = build_card(scan, cost, lockfile_name="toolledger.lock.json")
        html = render_report_html(scan, cost, card)
        desktop = [
            c for c in cost.client_totals() if c["client"] == "Claude Desktop"
        ][0]
        catalogue = desktop["catalogue_tokens"]
        self.assertIn(f"{catalogue['low']:,}-{catalogue['high']:,}", html)
        self.assertIn("unknown, no tool data for this client", html)
        widths = [float(w) for w in re.findall(r'width="([\d.]+)" height="14"', html)]
        self.assertIn(430.0, widths)
        self.assertIn('aria-label="Catalogue versus effective', html)

    def test_unknown_server_section_explains_how_to_price(self):
        html, _card = report_for([server("weather", client="Cursor")], {})
        self.assertIn("Unknown cost", html)
        self.assertIn("Unknown is", html)
        self.assertIn("--tools-file", html)
        self.assertIn("--probe", html)

    def test_provisional_label_and_reasons(self):
        html, card = report_for([server()], {})
        self.assertTrue(card.data["provisional"])
        self.assertIn("Provisional grade", html)
        self.assertIn("Cost is unknown for every server", html)
        self.assertIn("provisional", report_summary_line(card))

    def test_unused_not_assessed_and_drift_no_lockfile_notes(self):
        html, _card = report_for([server()], {"files": [tool()]})
        self.assertIn("Not assessed", html)
        self.assertIn("--include-transcripts", html)
        self.assertIn("No lockfile exists yet", html)
        self.assertIn("toolledger snapshot", html)

    def test_unused_states_rendered(self):
        servers = [
            server("files"),
            server("notes"),
            server("weather", client="Cursor"),
        ]
        evidence = Evidence(
            counts={("files", "read_file"): 4},
            files_scanned=2,
            covered_clients=["Claude Code"],
        )
        scan = ScanResult(servers=servers)
        unused = build_unused(scan, evidence)
        html, _card = report_for(
            servers,
            {"files": [tool()], "notes": [tool("create_note", "Make a note.")]},
            unused=unused,
        )
        self.assertIn("Used", html)
        self.assertIn("4 call(s)", html)
        self.assertIn("No evidence of use", html)
        self.assertIn("No evidence coverage", html)
        self.assertIn("Catalogue cost of priced no-evidence servers", html)

    def test_risk_guide_plain_language(self):
        flag = RiskFlag("plaintext_secret", "warning", "msg", key="API_KEY")
        html, _card = report_for([server(flags=[flag])], {"files": [tool()]})
        self.assertIn("Plaintext secret in a config file", html)
        self.assertIn("What to do:", html)
        self.assertIn("rotate the", html)
        self.assertIn("API_KEY", html)

    def test_escaping_and_secret_absence(self):
        evil = server("<script>alert(1)</script>")
        tools = {"<script>alert(1)</script>": [tool("<img src=x onerror=alert(2)>")]}
        html, _card = report_for([evil], tools)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertNotIn("<img src=x", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertEqual(html.count("<script"), 1)

    def test_self_contained_and_themes(self):
        html, _card = report_for([server()], {"files": [tool()]})
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertIn('data-tab="servers"', html)
        self.assertIn('data-tab="all"', html)
        self.assertNotIn("<link", html)
        self.assertNotIn("src=", html.replace("data-search=", ""))
        self.assertIn("Content-Security-Policy", html)
        self.assertIn("default-src 'none'", html)
        self.assertIn("prefers-color-scheme: dark", html)
        self.assertIn("@media print", html)
        self.assertIn("server-filter", html)

    def test_no_ai_look_markers(self):
        html, _card = report_for([server()], {"files": [tool()]})
        self.assertNotIn("linear-gradient", html)
        self.assertNotIn("box-shadow", html)
        self.assertNotIn("backdrop-filter", html)

    def test_deterministic_render(self):
        first, _ = report_for([server()], {"files": [tool()]})
        second, _ = report_for([server()], {"files": [tool()]})
        self.assertEqual(first, second)


class ReportCliTests(unittest.TestCase):
    def make_home(self, tmp, secret=False):
        home = Path(tmp) / "home"
        project = Path(tmp) / "project"
        project.mkdir(parents=True)
        env = {"API_KEY": PLANTED_SECRET} if secret else {}
        write_json(
            home / ".claude.json",
            {"mcpServers": {"files": {"command": "node", "args": ["srv.js"], "env": env}}},
        )
        tools = write_json(Path(tmp) / "tools.json", {"files": [tool()]})
        return home, project, tools

    def test_cli_writes_default_output_and_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, project, tools = self.make_home(tmp, secret=True)
            code, stdout, _stderr = run_cli(
                [
                    "report", "--home", str(home), "--project-dir", str(project),
                    "--tools-file", str(tools),
                ],
                cwd=tmp,
            )
            output = Path(tmp) / "toolledger-report.html"
            self.assertEqual(code, 1)
            self.assertTrue(output.is_file())
            self.assertIn("Wrote toolledger-report.html (grade", stdout)
            self.assertIn("1 plaintext secret(s)", stdout)
            html = output.read_text(encoding="utf-8")
            self.assertNotIn(PLANTED_SECRET, html)

    def test_cli_clean_report_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, project, tools = self.make_home(tmp)
            code, _out, _err = run_cli(
                [
                    "snapshot", "--home", str(home),
                    "--project-dir", str(project), "--tools-file", str(tools),
                ],
                cwd=tmp,
            )
            self.assertEqual(code, 0)
            code, stdout, _err = run_cli(
                [
                    "report", "--home", str(home),
                    "--project-dir", str(project), "--tools-file", str(tools),
                ],
                cwd=tmp,
            )
            self.assertEqual(code, 0)
            self.assertIn("grade A", stdout)
            self.assertIn("drift: none", stdout)

    def test_cli_explicit_missing_lockfile_is_usage_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, project, tools = self.make_home(tmp)
            code, _out, stderr = run_cli(
                [
                    "report", "--home", str(home),
                    "--project-dir", str(project),
                    "--against", str(Path(tmp) / "missing.lock.json"),
                ],
                cwd=tmp,
            )
            self.assertEqual(code, 2)
            self.assertIn("missing.lock.json", stderr)

    def test_cli_bad_date_is_usage_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, project, _tools = self.make_home(tmp)
            with self.assertRaises(SystemExit) as ctx:
                run_cli(
                    [
                        "report", "--home", str(home),
                        "--project-dir", str(project), "--date", "17-12-2026",
                    ],
                    cwd=tmp,
                )
            self.assertEqual(ctx.exception.code, 2)

    def test_cli_deterministic_bytes_and_open_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, project, tools = self.make_home(tmp)
            argv = [
                "report", "--home", str(home), "--project-dir", str(project),
                "--tools-file", str(tools), "--output", "r.html",
            ]
            run_cli(argv, cwd=tmp)
            first = (Path(tmp) / "r.html").read_bytes()
            with mock.patch.object(cli.webbrowser, "open", return_value=True) as opened:
                run_cli(argv + ["--open"], cwd=tmp)
            second = (Path(tmp) / "r.html").read_bytes()
            self.assertEqual(first, second)
            opened.assert_called_once()
            self.assertTrue(opened.call_args[0][0].startswith("file://"))

    def test_cli_transcript_content_never_leaks(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, project, tools = self.make_home(tmp)
            write_text(
                home / ".claude" / "projects" / "demo" / "session.jsonl",
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {
                            "content": [
                                {
                                    "type": "tool_use",
                                    "name": "mcp__files__read_file",
                                    "input": {"note": "planted transcript content"},
                                }
                            ]
                        },
                    }
                )
                + "\n",
            )
            code, _out, _err = run_cli(
                [
                    "report", "--home", str(home),
                    "--project-dir", str(project), "--tools-file", str(tools),
                    "--include-transcripts",
                ],
                cwd=tmp,
            )
            html = (Path(tmp) / "toolledger-report.html").read_text(encoding="utf-8")
            self.assertNotIn("planted transcript content", html)
            self.assertIn("1 call(s)", html)


class ExampleReportTests(unittest.TestCase):
    def test_example_report_exists_and_is_clean(self):
        example = ROOT / "examples" / "report-example.html"
        self.assertTrue(example.is_file())
        html = example.read_text(encoding="utf-8")
        for section in (
            "What to fix first", "How much space tools take in each app",
            "Each server and its tools", "Safety warnings", "Servers you may not use",
            "Changes since your saved snapshot",
        ):
            self.assertIn(section, html)
        self.assertNotIn("ghp_exampleplanted", html)
        self.assertNotIn("planted transcript content", html)
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertIn('data-tab="servers"', html)
        self.assertIn('data-tab="all"', html)


if __name__ == "__main__":
    unittest.main()
