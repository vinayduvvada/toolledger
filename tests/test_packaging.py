import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "toolledger" / "SKILL.md"
CLAUDE_PLUGIN = ROOT / ".claude-plugin" / "plugin.json"
CLAUDE_MARKETPLACE = ROOT / ".claude-plugin" / "marketplace.json"
CURSOR_PLUGIN = ROOT / ".cursor-plugin" / "plugin.json"
DISTRIBUTION = ROOT / "docs" / "distribution.md"


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def frontmatter(text):
    lines = text.splitlines()
    assert lines[0] == "---"
    end = lines.index("---", 1)
    fields = {}
    for line in lines[1:end]:
        if line and not line.startswith(" ") and ":" in line:
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip()
    return fields, "\n".join(lines[end + 1:])


class ManifestTests(unittest.TestCase):
    def test_claude_plugin_manifest(self):
        data = load_json(CLAUDE_PLUGIN)
        self.assertEqual(data["name"], "toolledger")
        self.assertRegex(data["name"], r"^[a-z0-9]+(-[a-z0-9]+)*$")
        self.assertIn("drift", data["description"].lower())
        self.assertIn("unused", data["description"].lower())
        self.assertEqual(data["author"]["name"], "Vinay")
        self.assertEqual(data["homepage"], "https://github.com/vinayduvvada/toolledger")
        self.assertEqual(data["repository"], data["homepage"])
        self.assertEqual(data["license"], "Apache-2.0")
        self.assertTrue(data["keywords"])
        skills_dir = (ROOT / data["skills"]).resolve()
        self.assertTrue((skills_dir / "toolledger" / "SKILL.md").is_file())

    def test_claude_marketplace_manifest(self):
        data = load_json(CLAUDE_MARKETPLACE)
        self.assertEqual(data["name"], "toolledger")
        self.assertEqual(data["owner"]["name"], "Vinay")
        self.assertTrue(data["metadata"]["description"])
        self.assertEqual(len(data["plugins"]), 1)
        plugin = data["plugins"][0]
        self.assertEqual(plugin["name"], "toolledger")
        self.assertEqual(plugin["source"], "./")
        self.assertEqual(plugin["license"], "Apache-2.0")
        self.assertIn("drift", plugin["description"].lower())

    def test_cursor_plugin_manifest(self):
        data = load_json(CURSOR_PLUGIN)
        self.assertEqual(data["name"], "toolledger")
        self.assertEqual(data["license"], "Apache-2.0")
        self.assertEqual(data["author"]["name"], "Vinay")
        skills_dir = (ROOT / data["skills"]).resolve()
        self.assertTrue((skills_dir / "toolledger" / "SKILL.md").is_file())

    def test_manifest_versions_absent_or_consistent(self):
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        match = re.search(r'^version = "([^"]+)"', pyproject, re.MULTILINE)
        self.assertIsNotNone(match)
        package_version = match.group(1)
        for path in (CLAUDE_PLUGIN, CURSOR_PLUGIN):
            version = load_json(path).get("version")
            if version is not None:
                self.assertEqual(version, package_version)
        marketplace_version = load_json(CLAUDE_MARKETPLACE)["plugins"][0].get("version")
        if marketplace_version is not None:
            self.assertEqual(marketplace_version, package_version)

    def test_manifests_have_no_forbidden_wording(self):
        for path in (CLAUDE_PLUGIN, CLAUDE_MARKETPLACE, CURSOR_PLUGIN):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("budget", text.lower())
            self.assertNotIn("\u2014", text)


class SkillTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = SKILL.read_text(encoding="utf-8")
        cls.fields, cls.body = frontmatter(cls.text)

    def test_frontmatter(self):
        self.assertEqual(self.fields["name"], "toolledger")
        self.assertEqual(self.fields["name"], SKILL.parent.name)
        description = self.fields["description"]
        self.assertTrue(description)
        self.assertLessEqual(len(description), 1024)
        lowered = description.lower()
        for trigger in ("drift", "unused", "mcp"):
            self.assertIn(trigger, lowered)
        self.assertEqual(self.fields["license"], "Apache-2.0")

    def test_consent_and_safety_rules_present(self):
        lowered = self.body.lower()
        required = [
            "ask the user before installing",
            "pinned version",
            "never print",
            "secret",
            "--probe",
            "explicit consent",
            "transcripts without explicit opt-in",
            "redact private paths",
            "never edit the user's mcp config files without explicit approval",
            "pre-release",
            "not be on pypi yet",
        ]
        for phrase in required:
            self.assertIn(phrase, lowered)

    def test_workflow_covers_commands(self):
        for command in ("scan", "cost", "unused", "snapshot", "diff", "check", "card", "report"):
            self.assertIn(f"toolledger {command}", self.body)

    def test_no_forbidden_install_patterns(self):
        lowered = self.text.lower()
        forbidden = [
            "curl",
            "wget",
            "| sh",
            "| bash",
            "base64 -d",
            "eval ",
            "chmod +x",
            "sudo ",
        ]
        for pattern in forbidden:
            self.assertNotIn(pattern, lowered)

    def test_no_secret_like_strings_or_forbidden_wording(self):
        self.assertNotIn("budget", self.text.lower())
        self.assertNotIn("\u2014", self.text)
        secret_patterns = [
            r"sk-[A-Za-z0-9]{16,}",
            r"ghp_[A-Za-z0-9]{16,}",
            r"AKIA[A-Z0-9]{16}",
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
        ]
        for pattern in secret_patterns:
            self.assertIsNone(re.search(pattern, self.text))


class DistributionDocTests(unittest.TestCase):
    @unittest.skipUnless(DISTRIBUTION.is_file(), "maintainer-only doc, not in public repo")
    def test_playbook_covers_surfaces_and_maintainer_actions(self):
        text = DISTRIBUTION.read_text(encoding="utf-8")
        for surface in (
            "Anthropic plugin directory",
            "awesome-copilot",
            "davila7",
            "skills.sh",
            "Cursor Marketplace",
            "Codex",
            "hesreallyhim",
            "VoltAgent",
            "wshobson",
        ):
            self.assertIn(surface, text)
        self.assertIn("paid", text.lower())
        self.assertIn("immutable", text.lower())
        self.assertIn("SkillSpector", text)
        self.assertIn("unverified", text.lower())
        self.assertNotIn("budget", text.lower())
        self.assertNotIn("\u2014", text)

    def test_manifest_includes_packaging_files(self):
        manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
        for entry in (
            ".claude-plugin/plugin.json",
            ".claude-plugin/marketplace.json",
            ".cursor-plugin/plugin.json",
            "recursive-include skills",
            "recursive-include docs",
        ):
            self.assertIn(entry, manifest)


if __name__ == "__main__":
    unittest.main()
