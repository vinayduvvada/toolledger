import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import write_json

from toolledger.cli import main
from toolledger.probe import display_command, redact_arg
from toolledger.parsing import build_server

FAKE = str(Path(__file__).resolve().parent / "fake_server.py")
PLANTED = "PLANTED-SECRET-VALUE-1234567890"


def run_cli(argv, input_fn=None):
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = main(argv, input_fn=input_fn)
    return code, stdout.getvalue(), stderr.getvalue()


class RedactionTests(unittest.TestCase):
    def test_redact_arg_shapes(self):
        self.assertEqual(redact_arg(f"--api-key={PLANTED}"), "--api-key=<redacted>")
        self.assertEqual(redact_arg(PLANTED, "--token"), "<redacted>")
        self.assertEqual(redact_arg(f"API_KEY={PLANTED}"), "API_KEY=<redacted>")
        self.assertNotIn(PLANTED, redact_arg(f"https://user:{PLANTED}@example.com/mcp?key={PLANTED}"))
        self.assertEqual(redact_arg("--verbose"), "--verbose")

    def test_display_command_redacts(self):
        server = build_server(
            "Claude Code",
            "files",
            {"command": "srv", "args": ["--api-key", PLANTED, "--verbose"]},
            "~/.claude.json",
            "user",
        )
        shown = display_command(server)
        self.assertNotIn(PLANTED, shown)
        self.assertIn("--verbose", shown)


class ProbeCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.project = self.root / "project"
        self.home.mkdir()
        self.project.mkdir()
        self.marker = self.root / "ran.marker"

    def tearDown(self):
        self.tmp.cleanup()
        os.environ.pop("TL_LEAKED_PARENT_VAR", None)
        os.environ.pop("TL_TEST_KEY", None)

    def cost_args(self, *extra):
        return ["cost", "--home", str(self.home), "--project-dir", str(self.project), *extra]

    def write_server(self, mode="normal", extra=None, name="files"):
        config = {
            "command": sys.executable,
            "args": [FAKE, mode, str(self.marker)],
        }
        if extra:
            config.update(extra)
        write_json(self.home / ".claude.json", {"mcpServers": {name: config}})

    def test_consent_declined_runs_nothing(self):
        self.write_server()
        code, out, err = run_cli(
            self.cost_args("--probe", "--json"), input_fn=lambda prompt: "n"
        )
        self.assertEqual(code, 0)
        self.assertFalse(self.marker.exists())
        payload = json.loads(out)
        self.assertEqual(payload["servers"][0]["probe_status"], "declined")
        self.assertIsNone(payload["servers"][0]["catalogue_tokens"])
        self.assertIn("Probe Claude Code server 'files'", err)

    def test_consent_accepted_prices_tools_with_pagination(self):
        self.write_server(extra={"env": {"API_KEY": PLANTED}})
        os.environ["TL_LEAKED_PARENT_VAR"] = "should-not-be-inherited"
        code, out, err = run_cli(
            self.cost_args("--probe", "--json"), input_fn=lambda prompt: "y"
        )
        self.assertEqual(code, 0)
        self.assertTrue(self.marker.exists())
        payload = json.loads(out)
        server = payload["servers"][0]
        self.assertEqual(server["data_source"], "probe")
        self.assertEqual(server["tool_count"], 3)
        names = [tool["name"] for tool in server["tools"]]
        self.assertIn("second_page_tool", names)
        # Configured env reached the server; parent env did not leak in.
        self.assertTrue(any(name.startswith("read_file_secret_scrubbed") for name in names))
        self.assertNotIn(PLANTED, out)
        self.assertNotIn(PLANTED, err)
        self.assertIn("API_KEY", err)

    def test_yes_skips_prompt_and_expands_env_reference(self):
        os.environ["TL_TEST_KEY"] = PLANTED
        self.write_server(extra={"env": {"API_KEY": "${TL_TEST_KEY}"}})

        def forbidden(prompt):
            raise AssertionError("prompt should be skipped with --yes")

        code, out, _err = run_cli(
            self.cost_args("--probe", "--yes", "--json"), input_fn=forbidden
        )
        self.assertEqual(code, 0)
        names = [t["name"] for t in json.loads(out)["servers"][0]["tools"]]
        self.assertTrue(any("_secret_" in name for name in names))
        self.assertNotIn(PLANTED, out)

    def test_secret_in_args_redacted_from_consent_display(self):
        config = {
            "command": sys.executable,
            "args": [FAKE, "normal", str(self.marker), f"--api-key={PLANTED}"],
        }
        write_json(self.home / ".claude.json", {"mcpServers": {"files": config}})
        code, out, err = run_cli(
            self.cost_args("--probe", "--json"), input_fn=lambda prompt: "n"
        )
        self.assertEqual(code, 0)
        self.assertNotIn(PLANTED, err)
        self.assertIn("--api-key=<redacted>", err)

    def test_timeout_kills_server(self):
        self.write_server(mode="slow")
        started = time.monotonic()
        code, out, _err = run_cli(
            self.cost_args("--probe", "--yes", "--timeout", "0.5", "--json")
        )
        elapsed = time.monotonic() - started
        self.assertEqual(code, 1)
        self.assertLess(elapsed, 10)
        server = json.loads(out)["servers"][0]
        self.assertEqual(server["probe_status"], "timeout")
        pid = int(self.marker.read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_oversized_output_capped_and_killed(self):
        self.write_server(mode="huge")
        started = time.monotonic()
        code, out, _err = run_cli(
            self.cost_args("--probe", "--yes", "--timeout", "5", "--json")
        )
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["servers"][0]["probe_status"], "oversized")

    def test_rpc_error_text_never_echoed(self):
        self.write_server(mode="rpc-error", extra={"env": {"API_KEY": PLANTED}})
        code, out, err = run_cli(self.cost_args("--probe", "--yes", "--json"))
        self.assertEqual(code, 1)
        self.assertNotIn(PLANTED, out)
        self.assertNotIn(PLANTED, err)
        self.assertIn("code -32000", json.loads(out)["servers"][0]["problem"])

    def test_http_server_probe_unsupported_no_contact(self):
        write_json(
            self.home / ".claude.json",
            {"mcpServers": {"remote": {"type": "http", "url": "https://example.invalid/mcp"}}},
        )
        code, out, _err = run_cli(self.cost_args("--probe", "--yes", "--json"))
        self.assertEqual(code, 1)
        server = json.loads(out)["servers"][0]
        self.assertEqual(server["probe_status"], "unsupported")
        self.assertIn("not contacted", server["problem"])

    def test_disabled_server_not_probed(self):
        self.write_server(extra={"disabled": True})
        code, out, _err = run_cli(self.cost_args("--probe", "--yes", "--json"))
        self.assertEqual(code, 0)
        self.assertFalse(self.marker.exists())
        self.assertEqual(
            json.loads(out)["servers"][0]["probe_status"], "skipped_disabled"
        )


if __name__ == "__main__":
    unittest.main()


class TerminalInputTests(unittest.TestCase):
    def test_prompt_goes_to_stderr_not_stdout(self):
        from toolledger.cli import _terminal_input

        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            with unittest.mock.patch.object(sys, "stdin", io.StringIO("y\n")):
                answer = _terminal_input("Run it? [y/N] ")
        self.assertEqual(answer.strip(), "y")
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("Run it?", stderr.getvalue())

    def test_eof_raises(self):
        from toolledger.cli import _terminal_input

        with contextlib.redirect_stderr(io.StringIO()):
            with unittest.mock.patch.object(sys, "stdin", io.StringIO("")):
                with self.assertRaises(EOFError):
                    _terminal_input("Run it? ")
