import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import PLANTED_SECRET, write_json, write_text

from toolledger.card import (
    badge_value,
    build_card,
    grade_for_score,
    render_badge_svg,
    render_card_html,
    render_card_markdown,
    render_card_svg,
    render_card_terminal,
)
from toolledger.cli import main
from toolledger.cost import build_cost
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


def server(name="files", client="Claude Code", flags=None, endpoint="srv"):
    return ServerRecord(
        client=client,
        name=name,
        transport="stdio",
        endpoint=endpoint,
        source="~/.claude.json",
        risk_flags=flags or [],
    )


def tool(name="read_file", description="Read a file."):
    return {
        "name": name,
        "description": description,
        "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}},
    }


def card_for(servers, tools=None, diff="none", unused=None):
    scan = ScanResult(servers=servers)
    cost = build_cost(scan, tools or {})
    diff_result = None
    if diff == "clean":
        snapshot, _ = build_snapshot(scan, tools or {})
        diff_result = compute_diff(snapshot, snapshot)
    elif diff == "drift":
        old, _ = build_snapshot(scan, tools or {})
        changed = {name: [dict(t) for t in items] for name, items in (tools or {}).items()}
        for items in changed.values():
            if items:
                items[0]["description"] = "Completely different description."
        new, _ = build_snapshot(scan, changed)
        diff_result = compute_diff(old, new)
    return build_card(
        scan, cost, unused=unused, diff=diff_result,
        lockfile_name="toolledger.lock.json",
    )


class GradingTests(unittest.TestCase):
    def test_grade_bands(self):
        self.assertEqual(grade_for_score(100), "A")
        self.assertEqual(grade_for_score(90), "A")
        self.assertEqual(grade_for_score(89), "B")
        self.assertEqual(grade_for_score(80), "B")
        self.assertEqual(grade_for_score(70), "C")
        self.assertEqual(grade_for_score(60), "D")
        self.assertEqual(grade_for_score(59), "F")
        self.assertEqual(grade_for_score(0), "F")

    def test_clean_full_data_grades_a(self):
        result = card_for([server()], {"files": [tool()]}, diff="clean")
        self.assertEqual(result.grade, "A")
        self.assertFalse(result.data["provisional"])
        self.assertEqual(result.data["deductions"], [])

    def test_plaintext_secret_heavy_deduction(self):
        flag = RiskFlag("plaintext_secret", "warning", "msg", key="API_KEY")
        result = card_for([server(flags=[flag])], {"files": [tool()]}, diff="clean")
        self.assertEqual(result.data["score"], 75)
        self.assertEqual(result.grade, "C")
        self.assertTrue(result.has_problems)

    def test_two_plaintext_secrets_fail(self):
        flags = [
            RiskFlag("plaintext_secret", "warning", "m", key="A"),
            RiskFlag("plaintext_secret", "warning", "m", key="B"),
        ]
        result = card_for([server(flags=flags)], {"files": [tool()]}, diff="clean")
        self.assertEqual(result.data["score"], 50)
        self.assertEqual(result.grade, "F")

    def test_unknown_cost_caps_at_c_and_provisional(self):
        result = card_for([server()], {}, diff="clean")
        self.assertTrue(result.data["provisional"])
        self.assertEqual(result.data["score"], 79)
        self.assertEqual(result.grade, "C")

    def test_partial_cost_caps_at_b(self):
        servers = [server("files"), server("github")]
        result = card_for(servers, {"files": [tool()]}, diff="clean")
        self.assertTrue(result.data["provisional"])
        self.assertEqual(result.data["score"], 89)
        self.assertEqual(result.grade, "B")

    def test_no_lockfile_caps_at_b(self):
        result = card_for([server()], {"files": [tool()]}, diff="none")
        self.assertTrue(result.data["provisional"])
        self.assertEqual(result.data["score"], 89)
        self.assertEqual(result.data["drift"]["status"], "no_lockfile")

    def test_drift_deductions(self):
        result = card_for([server()], {"files": [tool()]}, diff="drift")
        self.assertEqual(result.data["drift"]["status"], "drift")
        codes = {item["code"] for item in result.data["deductions"]}
        self.assertIn("drift_high", codes)
        self.assertEqual(result.data["score"], 90)
        self.assertTrue(result.has_problems)

    def test_no_servers_no_grade(self):
        result = card_for([], {})
        self.assertIsNone(result.grade)
        self.assertIsNone(result.data["score"])
        self.assertIn("No servers found", render_card_terminal(result))
        self.assertEqual(badge_value(result), "no servers")

    def test_effective_cost_band_deduction(self):
        big = tool(description="x" * 80000)
        result = card_for(
            [server(client="Claude Desktop")], {"files": [big]}, diff="clean"
        )
        codes = {item["code"]: item["points"] for item in result.data["deductions"]}
        self.assertIn("effective_cost", codes)
        self.assertGreaterEqual(codes["effective_cost"], 20)

    def test_no_evidence_share_deduction(self):
        servers = [server("files"), server("github")]
        tools = {"files": [tool()], "github": [tool("search", "y" * 2000)]}
        scan = ScanResult(servers=servers)
        evidence = Evidence(files_scanned=1, covered_clients=["Claude Code"])
        evidence.counts[("files", "read_file")] = 3
        unused = build_unused(scan, evidence, tools_by_server=tools)
        result = card_for(servers, tools, diff="clean", unused=unused)
        codes = {item["code"] for item in result.data["deductions"]}
        self.assertIn("no_evidence_cost", codes)
        self.assertIsNotNone(
            result.data["unused"]["no_evidence_catalogue_tokens"]
        )


class FormatTests(unittest.TestCase):
    def setUp(self):
        self.result = card_for([server()], {"files": [tool()]}, diff="clean")

    def test_terminal_format(self):
        text = render_card_terminal(self.result)
        self.assertIn("Grade: A", text)
        self.assertIn("Claude Code", text)
        self.assertIn("docs/grading.md", text)
        self.assertNotIn("\x1b", text)

    def test_terminal_color_only_when_requested(self):
        self.assertIn("\x1b[", render_card_terminal(self.result, color=True))

    def test_markdown_format_table(self):
        text = render_card_markdown(self.result)
        self.assertIn("## toolledger card", text)
        self.assertIn("| Claude Code | 1 | 1 |", text)

    def test_html_self_contained(self):
        text = render_card_html(self.result)
        self.assertIn("<!DOCTYPE html>", text)
        self.assertNotIn("<script", text)
        self.assertNotIn("http://", text)
        self.assertNotIn("https://", text)
        self.assertNotIn("<link", text)

    def test_svg_valid_xml(self):
        text = render_card_svg(self.result)
        root = ET.fromstring(text)
        self.assertTrue(root.tag.endswith("svg"))

    def test_badge_valid_xml_and_value(self):
        text = render_badge_svg(self.result)
        ET.fromstring(text)
        self.assertIn("toolledger", text)
        self.assertTrue(badge_value(self.result).startswith("A "))

    def test_deterministic_output(self):
        again = card_for([server()], {"files": [tool()]}, diff="clean")
        self.assertEqual(
            render_card_html(self.result), render_card_html(again)
        )
        self.assertEqual(
            render_card_svg(self.result), render_card_svg(again)
        )
        self.assertEqual(
            json.dumps(self.result.to_dict(), sort_keys=True),
            json.dumps(again.to_dict(), sort_keys=True),
        )


class EscapingTests(unittest.TestCase):
    def setUp(self):
        evil = server(name='<script>alert("x")</script>|pipe')
        self.result = card_for([evil], {}, diff="none")

    def test_html_escapes_markup(self):
        text = render_card_html(self.result)
        self.assertNotIn("<script>alert", text)

    def test_svg_escapes_markup_and_parses(self):
        text = render_card_svg(self.result)
        self.assertNotIn("<script>", text)
        ET.fromstring(text)
        ET.fromstring(render_badge_svg(self.result))

    def test_markdown_escapes_pipe_and_markup(self):
        # Server names appear via deductions or not at all; client is safe.
        # Exercise the escaper through a drift change detail instead.
        scan = ScanResult(servers=[server(name="a|b<c>")])
        cost = build_cost(scan, {})
        old, _ = build_snapshot(scan, {})
        new_scan = ScanResult(servers=[server(name="a|b<c>", endpoint="other")])
        new, _ = build_snapshot(new_scan, {})
        diff = compute_diff(old, new)
        result = build_card(scan, cost, diff=diff, lockfile_name="x.json")
        text = render_card_markdown(result)
        self.assertNotIn("a|b<c>", text)


class CardCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.project = self.root / "project"
        self.home.mkdir()
        self.project.mkdir()
        write_json(
            self.home / ".claude.json",
            {
                "mcpServers": {
                    "files": {
                        "command": "srv",
                        "env": {"API_KEY": PLANTED_SECRET},
                    }
                }
            },
        )
        self.tools = write_json(
            self.root / "tools.json", {"files": [tool()]}
        )

    def tearDown(self):
        self.tmp.cleanup()

    def card_args(self, *extra):
        return [
            "card",
            "--home", str(self.home),
            "--project-dir", str(self.project),
            "--tools-file", str(self.tools),
            *extra,
        ]

    def test_card_terminal_exit_one_on_plaintext(self):
        code, out, _err = run_cli(self.card_args(), cwd=self.project)
        self.assertEqual(code, 1)
        self.assertIn("Grade:", out)
        self.assertIn("plaintext secret", out)
        self.assertNotIn(PLANTED_SECRET, out)

    def test_card_json_shape_and_secret_absent(self):
        code, out, _err = run_cli(self.card_args("--json"), cwd=self.project)
        self.assertEqual(code, 1)
        payload = json.loads(out)
        self.assertEqual(payload["command"], "card")
        self.assertEqual(payload["schema_version"], 1)
        self.assertIn(payload["grade"], "ABCDF")
        self.assertNotIn(PLANTED_SECRET, out)

    def test_card_all_formats_secret_absent(self):
        for fmt in ("terminal", "markdown", "html", "svg"):
            with self.subTest(fmt=fmt):
                code, out, _err = run_cli(
                    self.card_args("--format", fmt), cwd=self.project
                )
                self.assertEqual(code, 1)
                self.assertNotIn(PLANTED_SECRET, out)
        code, out, _err = run_cli(
            self.card_args("--format", "svg"), cwd=self.project
        )
        ET.fromstring(out)

    def test_card_output_and_badge_files(self):
        output = self.root / "card.html"
        badge = self.root / "badge.svg"
        code, out, _err = run_cli(
            self.card_args(
                "--format", "html",
                "--output", str(output),
                "--badge", str(badge),
            ),
            cwd=self.project,
        )
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("<!DOCTYPE html>", output.read_text(encoding="utf-8"))
        ET.fromstring(badge.read_text(encoding="utf-8"))
        self.assertNotIn(PLANTED_SECRET, output.read_text(encoding="utf-8"))

    def test_card_clean_exit_zero_with_lockfile(self):
        write_json(
            self.home / ".claude.json",
            {"mcpServers": {"files": {"command": "srv"}}},
        )
        code, _out, _err = run_cli(
            [
                "snapshot",
                "--home", str(self.home),
                "--project-dir", str(self.project),
                "--tools-file", str(self.tools),
                "--output", str(self.project / "toolledger.lock.json"),
            ],
            cwd=self.project,
        )
        self.assertEqual(code, 0)
        code, out, _err = run_cli(self.card_args(), cwd=self.project)
        self.assertEqual(code, 0, out)
        self.assertIn("Grade: A", out)
        self.assertIn("Drift: none", out)

    def test_card_explicit_missing_lockfile_is_usage_error(self):
        code, _out, err = run_cli(
            self.card_args("--against", str(self.root / "nope.json")),
            cwd=self.project,
        )
        self.assertEqual(code, 2)
        self.assertIn("lockfile does not exist", err)

    def test_card_json_and_format_conflict(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                run_cli(
                    self.card_args("--json", "--format", "html"),
                    cwd=self.project,
                )
        self.assertEqual(caught.exception.code, 2)

    def test_card_bad_date_is_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                run_cli(self.card_args("--date", "17-12-2026"), cwd=self.project)
        self.assertEqual(caught.exception.code, 2)

    def test_card_date_shown_when_given(self):
        code, out, _err = run_cli(
            self.card_args("--date", "2026-12-17"), cwd=self.project
        )
        self.assertIn("2026-12-17", out)

    def test_card_drift_exit_one(self):
        write_json(
            self.home / ".claude.json",
            {"mcpServers": {"files": {"command": "srv"}}},
        )
        run_cli(
            [
                "snapshot",
                "--home", str(self.home),
                "--project-dir", str(self.project),
                "--tools-file", str(self.tools),
                "--output", str(self.project / "toolledger.lock.json"),
            ],
            cwd=self.project,
        )
        write_json(
            self.root / "tools.json",
            {"files": [tool(description="Changed description entirely.")]},
        )
        code, out, _err = run_cli(self.card_args(), cwd=self.project)
        self.assertEqual(code, 1)
        self.assertIn("Drift: 1 change(s)", out)


def load_action_script():
    path = ROOT / ".github" / "scripts" / "pr_scorecard.py"
    spec = importlib.util.spec_from_file_location("pr_scorecard", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ActionScriptTests(unittest.TestCase):
    def test_marker_comment_build_and_find(self):
        script = load_action_script()
        body = script.build_comment("## toolledger card\n", None, None)
        self.assertIn(script.MARKER, body)
        comments = [
            {"id": 1, "body": "unrelated"},
            {"id": 2, "body": body},
        ]
        self.assertEqual(script.find_existing_comment(comments)["id"], 2)
        self.assertIsNone(script.find_existing_comment(comments[:1]))

    def test_comment_includes_gates_and_drift(self):
        script = load_action_script()
        check = {
            "gates": [
                {"name": "drift", "status": "fail", "reason": "1 change"},
                {"name": "secrets", "status": "pass", "reason": "none"},
            ]
        }
        diff = {
            "changes": [
                {
                    "severity": "high",
                    "type": "tool_description_changed",
                    "client": "Claude Code",
                    "server": "files",
                    "tool": "read_file",
                    "detail": "Description changed.",
                }
            ]
        }
        body = script.build_comment("card", check, diff)
        self.assertIn("FAIL drift", body)
        self.assertIn("tool_description_changed", body)
        self.assertIn("read_file", body)

    def test_command_building_from_inputs(self):
        script = load_action_script()
        inputs = {
            "lockfile": "toolledger.lock.json",
            "tools_file": "tools.json",
            "config_paths": ".mcp.json\n.cursor/mcp.json",
            "max_effective_tokens": "8000",
            "max_catalogue_tokens": "",
            "max_growth_percent": "10",
            "fail_on_drift": "true",
            "fail_on_plaintext_secrets": "false",
            "allow_unknown": "true",
        }
        check_cmd = script.build_check_command(inputs)
        self.assertIn("--max-effective-tokens", check_cmd)
        self.assertIn("8000", check_cmd)
        self.assertIn("--fail-on-drift", check_cmd)
        self.assertIn("--no-fail-on-plaintext-secrets", check_cmd)
        self.assertIn("--allow-unknown", check_cmd)
        self.assertEqual(check_cmd.count("--config"), 2)
        card_cmd = script.build_card_command(inputs)
        self.assertIn("--format", card_cmd)
        self.assertIn("markdown", card_cmd)

    def test_parse_comment_pages_concatenated_arrays(self):
        script = load_action_script()
        text = '[{"id": 1, "body": "a"}]\n[{"id": 2, "body": "b"}]\n'
        comments = script.parse_comment_pages(text)
        self.assertEqual([item["id"] for item in comments], [1, 2])
        self.assertEqual(script.parse_comment_pages("not json"), [])

    def test_action_yaml_parses_and_is_composite(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not available for YAML validation")
        data = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))
        self.assertEqual(data["runs"]["using"], "composite")
        for name in (
            "lockfile", "tools-file", "max-effective-tokens",
            "fail-on-drift", "install-from",
        ):
            self.assertIn(name, data["inputs"])


if __name__ == "__main__":
    unittest.main()
