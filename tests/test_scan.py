import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import PLANTED_SECRET, PLANTED_TOKEN, PLANTED_URL_PASSWORD, write_json, write_text

from toolledger.report import render_text
from toolledger.scan import run_scan


class ScanTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.project = self.root / "project"
        self.home.mkdir()
        self.project.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def scan(self, explicit=None):
        return run_scan(self.home, self.project, explicit)

    def server(self, result, name):
        matches = [s for s in result.servers if s.name == name]
        self.assertEqual(len(matches), 1, f"expected one server named {name}")
        return matches[0]

    def flag_codes(self, server):
        return [flag.code for flag in server.risk_flags]


class DiscoveryTests(ScanTestCase):
    def test_discovers_servers_across_clients(self):
        write_json(
            self.home / ".claude.json",
            {"mcpServers": {"files": {"command": "/usr/local/bin/mcp-files", "args": ["/tmp"]}}},
        )
        write_json(
            self.home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json",
            {"mcpServers": {"desktop": {"command": "node", "args": ["server.js"]}}},
        )
        write_json(
            self.home / ".cursor" / "mcp.json",
            {"mcpServers": {"cursor-srv": {"url": "https://mcp.example.com/mcp"}}},
        )
        write_json(
            self.project / ".vscode" / "mcp.json",
            {"servers": {"vscode-srv": {"type": "http", "url": "https://api.example.com/mcp"}}},
        )
        write_text(
            self.home / ".codex" / "config.toml",
            '[mcp_servers.codex-srv]\ncommand = "uvx"\nargs = ["some-server"]\n',
        )
        write_json(
            self.home / ".codeium" / "windsurf" / "mcp_config.json",
            {"mcpServers": {"wind": {"serverUrl": "https://wind.example.com/sse"}}},
        )
        result = self.scan()
        clients = {server.client for server in result.servers}
        expected = {"Claude Code", "Claude Desktop", "Cursor", "VS Code", "Codex", "Windsurf"}
        if sys.version_info < (3, 11):
            expected.discard("Codex")
        self.assertEqual(clients, expected)
        self.assertEqual(result.summary()["servers"], len(expected))
        if sys.version_info < (3, 11):
            self.assertEqual(len(result.errors), 1)
            self.assertIn("Python 3.11 or later", result.errors[0].error)
        else:
            self.assertEqual(result.errors, [])
        self.assertEqual(self.server(result, "files").endpoint, "mcp-files")
        self.assertEqual(self.server(result, "files").transport, "stdio")
        self.assertEqual(self.server(result, "cursor-srv").transport, "http")
        self.assertEqual(self.server(result, "cursor-srv").endpoint, "mcp.example.com")
        self.assertEqual(self.server(result, "wind").transport, "sse")

    def test_missing_configs_are_reported_not_errors(self):
        result = self.scan()
        self.assertEqual(result.servers, [])
        self.assertEqual(result.errors, [])
        self.assertTrue(all(c.status == "missing" for c in result.configs))
        self.assertIn("No MCP servers found", render_text(result))

    def test_project_configs_use_project_dir(self):
        write_json(
            self.project / ".mcp.json",
            {"mcpServers": {"proj": {"command": "proj-server"}}},
        )
        write_json(
            self.project / ".cursor" / "mcp.json",
            {"mcpServers": {"proj-cursor": {"command": "cursor-server"}}},
        )
        result = self.scan()
        self.assertEqual(self.server(result, "proj").scope, "project")
        self.assertEqual(self.server(result, "proj-cursor").client, "Cursor")

    def test_claude_code_nested_projects(self):
        write_json(
            self.home / ".claude.json",
            {
                "mcpServers": {"global": {"command": "global-server"}},
                "projects": {
                    "/Users/someone/work/app": {
                        "mcpServers": {"nested": {"command": "nested-server"}}
                    }
                },
            },
        )
        result = self.scan()
        nested = self.server(result, "nested")
        self.assertEqual(nested.scope, "project:app")
        self.assertNotIn("someone", render_text(result))
        self.assertNotIn("someone", json.dumps(result.to_dict()))

    def test_explicit_config_replaces_discovery(self):
        write_json(
            self.home / ".claude.json",
            {"mcpServers": {"global": {"command": "global-server"}}},
        )
        explicit = write_json(
            self.root / "elsewhere" / "custom.json",
            {"mcpServers": {"only": {"command": "only-server"}}},
        )
        result = self.scan([explicit])
        self.assertEqual([s.name for s in result.servers], ["only"])
        self.assertEqual(result.servers[0].client, "Custom")
        self.assertEqual(len(result.configs), 1)

    def test_explicit_missing_config_is_an_error(self):
        result = self.scan([self.root / "nope.json"])
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(result.errors[0].status, "error")

    def test_home_relative_source_paths_hide_username(self):
        write_json(
            self.home / ".cursor" / "mcp.json",
            {"mcpServers": {"srv": {"command": "srv"}}},
        )
        result = self.scan()
        self.assertEqual(self.server(result, "srv").source, "~/.cursor/mcp.json")


class ParsingTests(ScanTestCase):
    def test_vscode_servers_shape_and_inputs_ignored(self):
        write_json(
            self.project / ".vscode" / "mcp.json",
            {
                "inputs": [{"id": "api-key", "type": "promptString", "password": True}],
                "servers": {
                    "remote": {
                        "type": "http",
                        "url": "https://api.example.com/mcp",
                        "headers": {"Authorization": "Bearer ${input:api-key}"},
                    }
                },
            },
        )
        result = self.scan()
        server = self.server(result, "remote")
        self.assertEqual(server.header_keys, ["Authorization"])
        self.assertNotIn("plaintext_secret", self.flag_codes(server))

    def test_codex_toml_env_and_headers(self):
        if sys.version_info < (3, 11):
            self.skipTest("tomllib needs Python 3.11 or later")
        write_text(
            self.home / ".codex" / "config.toml",
            "\n".join(
                [
                    "[mcp_servers.local]",
                    'command = "my-server"',
                    'args = ["--flag"]',
                    'env_vars = ["HOME", "PATH"]',
                    "",
                    "[mcp_servers.local.env]",
                    'API_KEY = "' + PLANTED_SECRET + '"',
                    'REGION = "us-east"',
                    "",
                    "[mcp_servers.remote]",
                    'url = "https://codex.example.com/mcp"',
                    'bearer_token_env_var = "CODEX_TOKEN"',
                    "",
                    "[mcp_servers.remote.http_headers]",
                    'X-Team = "core"',
                ]
            ),
        )
        result = self.scan()
        local = self.server(result, "local")
        self.assertIn("API_KEY", local.env_keys)
        self.assertIn("HOME", local.env_keys)
        self.assertIn("plaintext_secret", self.flag_codes(local))
        remote = self.server(result, "remote")
        self.assertEqual(remote.transport, "http")
        self.assertIn("CODEX_TOKEN", remote.env_keys)
        self.assertEqual(remote.header_keys, ["X-Team"])
        self.assertNotIn(PLANTED_SECRET, json.dumps(result.to_dict()))

    def test_malformed_config_does_not_stop_scan(self):
        write_text(self.home / ".cursor" / "mcp.json", "{not json")
        write_json(
            self.home / ".claude.json",
            {"mcpServers": {"ok": {"command": "ok-server"}}},
        )
        result = self.scan()
        self.assertEqual([s.name for s in result.servers], ["ok"])
        self.assertEqual(len(result.errors), 1)
        self.assertIn("Invalid JSON", result.errors[0].error)
        self.assertIn("Config problems", render_text(result))

    def test_non_object_top_level_is_error(self):
        write_text(self.home / ".cursor" / "mcp.json", "[1, 2, 3]")
        result = self.scan()
        self.assertEqual(len(result.errors), 1)

    def test_server_without_command_or_url_flagged(self):
        write_json(
            self.home / ".claude.json",
            {"mcpServers": {"empty": {"env": {"REGION": "us"}}}},
        )
        server = self.server(self.scan(), "empty")
        self.assertEqual(server.transport, "unknown")
        self.assertIn("missing_command_or_url", self.flag_codes(server))

    def test_invalid_server_entry_flagged_not_fatal(self):
        write_json(
            self.home / ".claude.json",
            {"mcpServers": {"bad": "oops", "good": {"command": "good-server"}}},
        )
        result = self.scan()
        self.assertIn("invalid_server_config", self.flag_codes(self.server(result, "bad")))
        self.assertEqual(self.server(result, "good").endpoint, "good-server")


class SecretSafetyTests(ScanTestCase):
    def test_planted_secrets_never_appear_in_text_or_json(self):
        write_json(
            self.home / ".claude.json",
            {
                "mcpServers": {
                    "leaky": {
                        "command": "leaky-server",
                        "args": ["--api-key", PLANTED_SECRET],
                        "env": {
                            "OPENAI_API_KEY": PLANTED_SECRET,
                            "GITHUB_TOKEN": PLANTED_TOKEN,
                            "REGION": "us-east",
                        },
                        "headers": {"Authorization": "Bearer " + PLANTED_TOKEN},
                    },
                    "remote": {
                        "url": (
                            "https://user:" + PLANTED_URL_PASSWORD
                            + "@mcp.example.com/mcp?api_key=" + PLANTED_SECRET
                        )
                    },
                }
            },
        )
        result = self.scan()
        text = render_text(result)
        payload = json.dumps(result.to_dict())
        for planted in (PLANTED_SECRET, PLANTED_TOKEN, PLANTED_URL_PASSWORD):
            self.assertNotIn(planted, text)
            self.assertNotIn(planted, payload)
        self.assertGreaterEqual(result.summary()["plaintext_secrets"], 4)

    def test_secret_flag_reports_key_type_and_length_class_only(self):
        write_json(
            self.home / ".claude.json",
            {"mcpServers": {"srv": {"command": "srv", "env": {"MY_API_KEY": PLANTED_SECRET}}}},
        )
        flag = self.server(self.scan(), "srv").risk_flags[0]
        self.assertEqual(flag.code, "plaintext_secret")
        self.assertEqual(flag.key, "MY_API_KEY")
        self.assertEqual(flag.secret_type, "api_key")
        self.assertEqual(flag.length_class, "long")
        self.assertIn("~/.claude.json", flag.message)

    def test_env_references_and_placeholders_not_flagged(self):
        write_json(
            self.home / ".claude.json",
            {
                "mcpServers": {
                    "srv": {
                        "command": "srv",
                        "env": {
                            "API_KEY": "${API_KEY}",
                            "OTHER_TOKEN": "$OTHER_TOKEN",
                            "THIRD_SECRET": "your-secret-here",
                        },
                    }
                }
            },
        )
        server = self.server(self.scan(), "srv")
        self.assertNotIn("plaintext_secret", self.flag_codes(server))
        self.assertEqual(server.env_keys, ["API_KEY", "OTHER_TOKEN", "THIRD_SECRET"])

    def test_url_credentials_and_query_stripped_from_endpoint(self):
        write_json(
            self.home / ".cursor" / "mcp.json",
            {
                "mcpServers": {
                    "remote": {
                        "url": "https://user:" + PLANTED_URL_PASSWORD
                        + "@mcp.example.com:8443/mcp?token=" + PLANTED_TOKEN + "#frag"
                    }
                }
            },
        )
        server = self.server(self.scan(), "remote")
        self.assertEqual(server.endpoint, "mcp.example.com:8443")
        self.assertIn("plaintext_secret", self.flag_codes(server))


class RiskFlagTests(ScanTestCase):
    def test_non_https_remote_flagged_localhost_not(self):
        write_json(
            self.home / ".cursor" / "mcp.json",
            {
                "mcpServers": {
                    "remote": {"url": "http://mcp.example.com/mcp"},
                    "local": {"url": "http://localhost:8080/mcp"},
                }
            },
        )
        result = self.scan()
        self.assertIn("non_https_remote", self.flag_codes(self.server(result, "remote")))
        self.assertNotIn("non_https_remote", self.flag_codes(self.server(result, "local")))

    def test_shell_wrapped_command_flagged(self):
        write_json(
            self.home / ".claude.json",
            {
                "mcpServers": {
                    "wrapped": {"command": "bash", "args": ["-c", "run-server --flag"]},
                    "plain": {"command": "bash", "args": ["script.sh"]},
                }
            },
        )
        result = self.scan()
        self.assertIn("shell_wrapped_command", self.flag_codes(self.server(result, "wrapped")))
        self.assertNotIn("shell_wrapped_command", self.flag_codes(self.server(result, "plain")))

    def test_auto_install_runners_are_info_flags(self):
        write_json(
            self.home / ".claude.json",
            {
                "mcpServers": {
                    "npx-yes": {"command": "npx", "args": ["-y", "some-server"]},
                    "npx-plain": {"command": "npx", "args": ["some-server"]},
                    "uvx-srv": {"command": "uvx", "args": ["some-server"]},
                }
            },
        )
        result = self.scan()
        npx_yes = self.server(result, "npx-yes")
        self.assertIn("auto_install_runner", self.flag_codes(npx_yes))
        self.assertEqual(npx_yes.risk_flags[0].severity, "info")
        self.assertNotIn("auto_install_runner", self.flag_codes(self.server(result, "npx-plain")))
        self.assertIn("auto_install_runner", self.flag_codes(self.server(result, "uvx-srv")))

    def test_command_string_and_windows_path_basename(self):
        write_json(
            self.home / ".claude.json",
            {
                "mcpServers": {
                    "stringy": {"command": "npx -y some-server"},
                    "windows": {"command": "C:\\tools\\mcp-server.exe", "args": []},
                }
            },
        )
        result = self.scan()
        self.assertEqual(self.server(result, "stringy").endpoint, "npx")
        self.assertIn("auto_install_runner", self.flag_codes(self.server(result, "stringy")))
        self.assertEqual(self.server(result, "windows").endpoint, "mcp-server")


class ReviewFixTests(ScanTestCase):
    def test_disabled_server_gets_info_flag(self):
        write_json(
            self.home / ".claude.json",
            {"mcpServers": {"off": {"command": "off-server", "enabled": False}}},
        )
        server = self.server(self.scan(), "off")
        self.assertIn("disabled", self.flag_codes(server))
        self.assertEqual(server.risk_flags[0].severity, "info")

    def test_explicit_directory_config_error_message(self):
        result = self.scan([self.home])
        self.assertEqual(len(result.errors), 1)
        self.assertIn("directory", result.errors[0].error)

    def test_duplicate_explicit_configs_deduped(self):
        explicit = write_json(
            self.root / "custom.json",
            {"mcpServers": {"only": {"command": "only-server"}}},
        )
        result = self.scan([explicit, explicit])
        self.assertEqual(len(result.servers), 1)
        self.assertEqual(len(result.configs), 1)

    def test_malformed_toml_error_never_echoes_secret(self):
        if sys.version_info < (3, 11):
            self.skipTest("tomllib needs Python 3.11 or later")
        bad = write_text(
            self.root / "bad.toml",
            '[mcp_servers.x]\napi_key = "' + PLANTED_SECRET + '"\nbad line here\n',
        )
        result = self.scan([bad])
        self.assertEqual(len(result.errors), 1)
        self.assertNotIn(PLANTED_SECRET, result.errors[0].error)
        self.assertNotIn(PLANTED_SECRET, render_text(result))


class JsonShapeTests(ScanTestCase):
    def test_json_schema_shape(self):
        write_json(
            self.home / ".claude.json",
            {"mcpServers": {"srv": {"command": "srv", "env": {"REGION": "us"}}}},
        )
        payload = self.scan().to_dict()
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["command"], "scan")
        for key in (
            "servers",
            "clients_with_servers",
            "config_files_checked",
            "config_files_found",
            "config_errors",
            "warnings",
            "info_flags",
            "plaintext_secrets",
        ):
            self.assertIn(key, payload["summary"])
        server = payload["servers"][0]
        self.assertEqual(
            set(server),
            {
                "client",
                "name",
                "transport",
                "endpoint",
                "source",
                "scope",
                "env_keys",
                "header_keys",
                "risk_flags",
            },
        )
        config = payload["configs"][0]
        self.assertEqual(set(config), {"client", "path", "status", "server_count"})


if __name__ == "__main__":
    unittest.main()
