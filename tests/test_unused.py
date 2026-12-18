import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import write_json, write_text

from toolledger.cli import main

PLANTED_CONTENT = "PLANTED-TRANSCRIPT-CONTENT-abcdef"
TOOL = {
    "name": "read_file",
    "description": "Read a file from disk and return its contents to the model.",
    "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}},
}


def run_cli(argv):
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


def tool_use_line(tool_name):
    return json.dumps(
        {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "text", "text": PLANTED_CONTENT},
                    {"type": "tool_use", "name": tool_name, "input": {"path": PLANTED_CONTENT}},
                ]
            },
        }
    )


class UnusedCliTests(unittest.TestCase):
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
                    "files": {"command": "a"},
                    "idle-server": {"command": "b"},
                }
            },
        )
        write_json(
            self.home / ".cursor" / "mcp.json",
            {"mcpServers": {"cursor-only": {"command": "c"}}},
        )

    def tearDown(self):
        self.tmp.cleanup()

    def unused_args(self, *extra):
        return ["unused", "--home", str(self.home), "--project-dir", str(self.project), *extra]

    def write_transcripts(self, lines, name="session.jsonl"):
        path = self.home / ".claude" / "projects" / "proj" / name
        return write_text(path, "\n".join(lines) + "\n")

    def test_no_evidence_source_cannot_judge(self):
        code, out, _err = run_cli(self.unused_args("--json"))
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "no_evidence_source")
        self.assertTrue(all(s["status"] == "cannot_judge" for s in payload["servers"]))
        code, out, _err = run_cli(self.unused_args())
        self.assertIn("Cannot judge", out)
        self.assertIn("--include-transcripts", out)

    def test_transcript_evidence_counts_and_coverage(self):
        self.write_transcripts(
            [
                tool_use_line("mcp__files__read_file"),
                tool_use_line("mcp__files__read_file"),
                tool_use_line("mcp__files__write_file"),
                tool_use_line("mcp__ghost__haunt"),
                json.dumps({"type": "user", "message": {"content": "please use mcp__idle_server__wake now " + PLANTED_CONTENT}}),
                "{malformed json line",
            ]
        )
        code, out, _err = run_cli(self.unused_args("--include-transcripts", "--json"))
        self.assertEqual(code, 0)
        self.assertNotIn(PLANTED_CONTENT, out)
        payload = json.loads(out)
        by_name = {s["name"]: s for s in payload["servers"]}
        self.assertEqual(by_name["files"]["status"], "used")
        self.assertEqual(by_name["files"]["tool_calls"], 3)
        self.assertEqual(by_name["files"]["distinct_tools"], 2)
        # Free-text mention does not count as use.
        self.assertEqual(by_name["idle-server"]["status"], "no_evidence")
        self.assertEqual(by_name["cursor-only"]["status"], "no_coverage")
        coverage = payload["evidence_coverage"]
        self.assertEqual(coverage["files_scanned"], 1)
        self.assertEqual(coverage["covered_clients"], ["Claude Code"])
        self.assertEqual(coverage["malformed_lines_skipped"], 1)
        unconfigured = payload["unconfigured_servers_in_evidence"]
        self.assertEqual(unconfigured[0]["server"], "ghost")

    def test_evidence_dir_covers_all_clients(self):
        evidence_dir = self.root / "evidence"
        write_text(
            evidence_dir / "log.jsonl",
            tool_use_line("mcp__cursor_only__open") + "\n",
        )
        code, out, _err = run_cli(
            self.unused_args("--evidence-dir", str(evidence_dir), "--json")
        )
        self.assertEqual(code, 0)
        payload = json.loads(out)
        by_name = {s["name"]: s for s in payload["servers"]}
        self.assertEqual(by_name["cursor-only"]["status"], "used")
        self.assertEqual(by_name["files"]["status"], "no_evidence")
        self.assertEqual(payload["evidence_coverage"]["covered_clients"], "all")
        self.assertNotIn(PLANTED_CONTENT, out)

    def test_no_transcript_files_cannot_judge(self):
        code, out, _err = run_cli(self.unused_args("--include-transcripts", "--json"))
        self.assertEqual(code, 1)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "no_evidence_files")
        self.assertTrue(all(s["status"] == "cannot_judge" for s in payload["servers"]))

    def test_days_window_filters_old_files(self):
        old = self.write_transcripts([tool_use_line("mcp__files__read_file")], "old.jsonl")
        recent = self.write_transcripts([tool_use_line("mcp__idle_server__wake")], "recent.jsonl")
        old_time = time.time() - 30 * 86400
        os.utime(old, (old_time, old_time))
        code, out, _err = run_cli(
            self.unused_args("--include-transcripts", "--days", "7", "--json")
        )
        self.assertEqual(code, 0)
        payload = json.loads(out)
        by_name = {s["name"]: s for s in payload["servers"]}
        self.assertEqual(by_name["files"]["status"], "no_evidence")
        self.assertEqual(by_name["idle-server"]["status"], "used")
        self.assertEqual(payload["evidence_coverage"]["files_skipped_by_window"], 1)
        self.assertEqual(payload["evidence_coverage"]["window_days"], 7)

    def test_tools_file_prices_no_evidence_servers(self):
        self.write_transcripts([tool_use_line("mcp__files__read_file")])
        tools = write_json(self.root / "tools.json", {"idle-server": [TOOL]})
        code, out, _err = run_cli(
            self.unused_args(
                "--include-transcripts", "--tools-file", str(tools), "--json"
            )
        )
        self.assertEqual(code, 0)
        payload = json.loads(out)
        headline = payload["no_evidence_catalogue_tokens"]
        self.assertEqual(headline["servers_priced"], 1)
        self.assertGreater(headline["high"], headline["low"])
        code, out, _err = run_cli(
            self.unused_args("--include-transcripts", "--tools-file", str(tools))
        )
        self.assertIn("Catalogue cost of no-evidence servers", out)
        self.assertNotIn(PLANTED_CONTENT, out)


if __name__ == "__main__":
    unittest.main()
