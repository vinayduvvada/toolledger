import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import PLANTED_SECRET, write_json, write_text

from toolledger import __version__
from toolledger.cli import main


def run_cli(argv):
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.project = self.root / "project"
        self.home.mkdir()
        self.project.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def scan_args(self, *extra):
        return ["scan", "--home", str(self.home), "--project-dir", str(self.project), *extra]

    def test_scan_text_exit_zero(self):
        write_json(
            self.home / ".claude.json",
            {"mcpServers": {"srv": {"command": "srv"}}},
        )
        code, out, _err = run_cli(self.scan_args())
        self.assertEqual(code, 0)
        self.assertIn("Reads your configs, runs nothing, sends nothing.", out)
        self.assertIn("srv", out)

    def test_scan_json_exit_zero_and_parseable(self):
        write_json(
            self.home / ".claude.json",
            {"mcpServers": {"srv": {"command": "srv", "env": {"API_KEY": PLANTED_SECRET}}}},
        )
        code, out, _err = run_cli(self.scan_args("--json"))
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["summary"]["servers"], 1)
        self.assertNotIn(PLANTED_SECRET, out)

    def test_scan_config_problems_exit_one(self):
        write_text(self.home / ".cursor" / "mcp.json", "{broken")
        code, out, _err = run_cli(self.scan_args())
        self.assertEqual(code, 1)
        self.assertIn("Config problems", out)

    def test_scan_explicit_config_flag_repeatable(self):
        first = write_json(self.root / "a.json", {"mcpServers": {"a": {"command": "a"}}})
        second = write_json(self.root / "b.json", {"servers": {"b": {"command": "b"}}})
        code, out, _err = run_cli(
            ["scan", "--config", str(first), "--config", str(second), "--json"]
        )
        self.assertEqual(code, 0)
        names = [s["name"] for s in json.loads(out)["servers"]]
        self.assertEqual(names, ["a", "b"])

    def test_scan_bad_home_is_usage_error(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as caught:
                main(["scan", "--home", str(self.root / "no-such-dir")])
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("--home is not a directory", stderr.getvalue())

    def test_card_command_is_implemented(self):
        write_json(
            self.home / ".claude.json",
            {"mcpServers": {"srv": {"command": "srv"}}},
        )
        old_cwd = Path.cwd()
        os.chdir(self.project)
        try:
            code, out, _err = run_cli(
                [
                    "card",
                    "--home", str(self.home),
                    "--project-dir", str(self.project),
                    "--json",
                ]
            )
        finally:
            os.chdir(old_cwd)
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["command"], "card")
        self.assertTrue(payload["provisional"])

    def test_no_command_prints_help_exit_zero(self):
        code, out, _err = run_cli([])
        self.assertEqual(code, 0)
        self.assertIn("scan", out)
        self.assertIn("cost", out)

    def test_version_flag(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            with self.assertRaises(SystemExit) as caught:
                main(["--version"])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn(f"toolledger {__version__}", stdout.getvalue())

    def test_python_dash_m_entry_point(self):
        write_json(
            self.home / ".claude.json",
            {"mcpServers": {"srv": {"command": "srv"}}},
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT / "src")
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "toolledger",
                "scan",
                "--home",
                str(self.home),
                "--project-dir",
                str(self.project),
                "--json",
            ],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["summary"]["servers"], 1)


if __name__ == "__main__":
    unittest.main()
