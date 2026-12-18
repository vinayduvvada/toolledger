import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import write_json

from toolledger.cli import main
from toolledger.tokens import range_for_chars, serialize_tool, stub_range
from toolledger.toolsfile import load_tools_files

TOOL = {
    "name": "read_file",
    "description": "Read a file from disk and return its contents to the model.",
    "inputSchema": {
        "type": "object",
        "properties": {"path": {"type": "string", "description": "File path"}},
        "required": ["path"],
    },
}
SMALL_TOOL = {"name": "ping", "description": "Ping.", "inputSchema": {"type": "object"}}


def run_cli(argv, input_fn=None):
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = main(argv, input_fn=input_fn)
    return code, stdout.getvalue(), stderr.getvalue()


class TokenMathTests(unittest.TestCase):
    def test_range_math(self):
        tokens = range_for_chars(450)
        self.assertEqual(tokens.low, 100)
        self.assertEqual(tokens.high, 129)

    def test_range_floor_and_zero(self):
        self.assertEqual(range_for_chars(0).to_dict(), {"low": 0, "high": 0})
        self.assertEqual(range_for_chars(1).low, 1)

    def test_serialization_excludes_extra_fields(self):
        tool = dict(TOOL, annotations={"x": "y" * 500}, outputSchema={"type": "object"})
        self.assertNotIn("annotations", serialize_tool(tool))
        self.assertEqual(len(serialize_tool(tool)), len(serialize_tool(TOOL)))

    def test_stub_is_cheaper_than_full_tool(self):
        self.assertLess(stub_range("read_file").high, range_for_chars(len(serialize_tool(TOOL))).low)


class ToolsFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def load(self, data, name="tools.json"):
        path = write_json(self.root / name, data)
        return load_tools_files([path])

    def test_mapping_of_lists(self):
        loaded, problems = self.load({"files": [TOOL]})
        self.assertEqual(problems, [])
        self.assertEqual(loaded["files"][0]["name"], "read_file")

    def test_mapping_of_tools_objects(self):
        loaded, problems = self.load({"files": {"tools": [TOOL]}})
        self.assertEqual(problems, [])
        self.assertIn("files", loaded)

    def test_raw_tools_list_is_unnamed(self):
        loaded, _problems = self.load({"tools": [TOOL]})
        self.assertIn(None, loaded)

    def test_jsonrpc_wrapped(self):
        loaded, _problems = self.load(
            {"jsonrpc": "2.0", "id": 2, "result": {"tools": [TOOL]}}
        )
        self.assertIn(None, loaded)

    def test_bare_list(self):
        loaded, _problems = self.load([TOOL])
        self.assertIn(None, loaded)

    def test_invalid_entries_and_missing_file(self):
        loaded, problems = self.load({"files": [{"description": "no name"}, TOOL]})
        self.assertEqual(len(loaded["files"]), 1)
        self.assertTrue(problems)
        _loaded, problems = load_tools_files([self.root / "missing.json"])
        self.assertTrue(any("does not exist" in p for p in problems))


class CostCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.project = self.root / "project"
        self.home.mkdir()
        self.project.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def cost_args(self, *extra):
        return ["cost", "--home", str(self.home), "--project-dir", str(self.project), *extra]

    def write_claude(self, servers):
        write_json(self.home / ".claude.json", {"mcpServers": servers})

    def test_unknown_cost_without_data_source(self):
        self.write_claude({"files": {"command": "files-server"}})
        code, out, _err = run_cli(self.cost_args("--json"))
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertIsNone(payload["summary"]["catalogue_tokens"])
        self.assertIsNone(payload["servers"][0]["catalogue_tokens"])
        self.assertEqual(payload["servers"][0]["data_source"], "unknown")
        code, out, _err = run_cli(self.cost_args())
        self.assertEqual(code, 0)
        self.assertIn("cost unknown", out)
        self.assertIn("--probe", out)
        self.assertIn("--tools-file", out)

    def test_cost_from_tools_file_with_deferral(self):
        self.write_claude({"files": {"command": "files-server"}})
        write_json(
            self.home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json",
            {"mcpServers": {"files": {"command": "files-server"}}},
        )
        tools = write_json(self.root / "tools.json", {"files": [TOOL, SMALL_TOOL]})
        code, out, _err = run_cli(self.cost_args("--tools-file", str(tools), "--json"))
        self.assertEqual(code, 0)
        payload = json.loads(out)
        by_client = {c["client"]: c for c in payload["clients"]}
        code_client = by_client["Claude Code"]
        desktop = by_client["Claude Desktop"]
        self.assertEqual(code_client["deferral_mode"], "deferred")
        self.assertLess(
            code_client["effective_turn_zero_tokens"]["high"],
            code_client["catalogue_tokens"]["low"],
        )
        self.assertEqual(desktop["deferral_mode"], "full")
        self.assertEqual(
            desktop["effective_turn_zero_tokens"], desktop["catalogue_tokens"]
        )
        self.assertEqual(payload["method"]["deferral_model"]["as_of"], "2026-12-17")
        self.assertEqual(payload["top_tools"][0]["name"], "read_file")

    def test_codex_unknown_deferral_spans_stub_to_full(self):
        write_json(self.root / "cfg.json", {"mcpServers": {"files": {"command": "x"}}})
        # Explicit config under a Codex-looking path gets the Codex label.
        codex_dir = self.root / ".codex"
        codex_dir.mkdir()
        config = write_json(codex_dir / "mcp.json", {"mcpServers": {"files": {"command": "x"}}})
        tools = write_json(self.root / "tools.json", {"files": [TOOL]})
        code, out, _err = run_cli(
            ["cost", "--config", str(config), "--tools-file", str(tools), "--json"]
        )
        self.assertEqual(code, 0)
        server = json.loads(out)["servers"][0]
        self.assertEqual(server["client"], "Codex")
        self.assertEqual(server["effective_basis"], "unknown_stub_to_full")
        self.assertEqual(
            server["effective_turn_zero_tokens"]["high"],
            server["catalogue_tokens"]["high"],
        )
        self.assertLess(
            server["effective_turn_zero_tokens"]["low"],
            server["catalogue_tokens"]["low"],
        )

    def test_raw_tools_file_ambiguous_needs_server_flag(self):
        self.write_claude(
            {"files": {"command": "a"}, "github": {"command": "b"}}
        )
        tools = write_json(self.root / "tools.json", {"tools": [TOOL]})
        code, out, _err = run_cli(self.cost_args("--tools-file", str(tools), "--json"))
        self.assertEqual(code, 1)
        payload = json.loads(out)
        self.assertTrue(any("--server" in p for p in payload["problems"]))
        self.assertIsNone(payload["summary"]["catalogue_tokens"])
        code, out, _err = run_cli(
            self.cost_args("--tools-file", str(tools), "--server", "files", "--json")
        )
        self.assertEqual(code, 0)
        payload = json.loads(out)
        priced = [s for s in payload["servers"] if s["catalogue_tokens"]]
        self.assertEqual([s["name"] for s in priced], ["files"])

    def test_raw_tools_file_single_server_auto_matches(self):
        self.write_claude({"files": {"command": "a"}})
        tools = write_json(
            self.root / "tools.json",
            {"jsonrpc": "2.0", "id": 1, "result": {"tools": [TOOL]}},
        )
        code, out, _err = run_cli(self.cost_args("--tools-file", str(tools), "--json"))
        self.assertEqual(code, 0)
        self.assertIsNotNone(json.loads(out)["summary"]["catalogue_tokens"])

    def test_unmatched_tools_server_is_problem(self):
        self.write_claude({"files": {"command": "a"}})
        tools = write_json(self.root / "tools.json", {"ghost": [TOOL]})
        code, out, _err = run_cli(self.cost_args("--tools-file", str(tools), "--json"))
        self.assertEqual(code, 1)
        self.assertTrue(any("ghost" in p for p in json.loads(out)["problems"]))

    def test_missing_tools_file_exit_one(self):
        self.write_claude({"files": {"command": "a"}})
        code, out, _err = run_cli(
            self.cost_args("--tools-file", str(self.root / "nope.json"), "--json")
        )
        self.assertEqual(code, 1)
        self.assertTrue(json.loads(out)["problems"])

    def test_yes_without_probe_is_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                main(self.cost_args("--yes"))
        self.assertEqual(caught.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
