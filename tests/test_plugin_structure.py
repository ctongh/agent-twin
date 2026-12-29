"""Static checks that keep the plugin's layers in sync (CLAUDE.md invariants)."""
import json
import re
import unittest

from helpers import REPO


def frontmatter(path):
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        return None
    out = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


class PluginStructureTest(unittest.TestCase):
    def test_manifests_parse_and_versions_match(self):
        plugin = json.loads((REPO / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        market = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        entry = next(p for p in market["plugins"] if p["name"] == plugin["name"])
        self.assertEqual(entry["version"], plugin["version"])
        self.assertTrue((REPO / plugin["hooks"]).exists())

    def test_hook_points_at_existing_scripts(self):
        hooks = json.loads((REPO / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        for group in hooks["hooks"].values():
            for entry in group:
                for h in entry["hooks"]:
                    for rel in re.findall(r"\$\{CLAUDE_PLUGIN_ROOT\}/([\w/.\-]+)", h["command"]):
                        self.assertTrue((REPO / rel).exists(), rel)

    def test_every_command_routes_to_a_skill(self):
        commands = sorted(p.stem for p in (REPO / "commands").glob("*.md"))
        skills = sorted(p.parent.name for p in (REPO / "skills").glob("*/SKILL.md"))
        self.assertEqual(commands, skills)
        for name in commands:
            fm = frontmatter(REPO / "skills" / name / "SKILL.md")
            self.assertIsNotNone(fm, name)
            self.assertEqual(fm.get("name"), name)
            self.assertTrue(fm.get("description"), name)
            self.assertIn("skills/%s/SKILL.md" % name,
                          (REPO / "commands" / ("%s.md" % name)).read_text(encoding="utf-8"))

    def test_agents_have_valid_frontmatter(self):
        for p in (REPO / "agents").glob("*.md"):
            fm = frontmatter(p)
            self.assertIsNotNone(fm, p.name)
            self.assertEqual(fm.get("name"), p.stem)
            self.assertTrue(fm.get("tools"), p.name)
            if "model" in fm:
                self.assertIn(fm["model"], {"sonnet", "opus", "haiku", "inherit"}, p.name)

    def test_dispatched_agents_exist(self):
        skill_text = (REPO / "skills" / "run_pipeline" / "SKILL.md").read_text(encoding="utf-8")
        for name in set(re.findall(r'subagent_type="([\w\-]+)"', skill_text)):
            self.assertTrue((REPO / "agents" / ("%s.md" % name)).exists(), name)

    def test_readme_command_tables_list_every_command(self):
        commands = {p.stem for p in (REPO / "commands").glob("*.md")}
        for doc in ("README.md", "README.zh-TW.md", "CLAUDE.md"):
            text = (REPO / doc).read_text(encoding="utf-8")
            for c in commands:
                self.assertTrue("`/%s`" % c in text, "%s missing /%s" % (doc, c))


if __name__ == "__main__":
    unittest.main()
