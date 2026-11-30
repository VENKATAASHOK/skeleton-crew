"""Smoke tests for the plugin's manifests and component files.

These guard the shape of the repository itself: the manifests parse, required
fields exist, the marketplace points at this plugin, hooks.json is well-formed,
and every skill and agent file has the frontmatter the plugin loader expects.
"""
import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN_JSON = os.path.join(ROOT, ".claude-plugin", "plugin.json")
MARKETPLACE_JSON = os.path.join(ROOT, ".claude-plugin", "marketplace.json")
HOOKS_JSON = os.path.join(ROOT, "hooks", "hooks.json")
SKILLS_DIR = os.path.join(ROOT, "skills")
AGENTS_DIR = os.path.join(ROOT, "agents")

KEBAB = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
SKILL_MAX_LINES = 500


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read_frontmatter(path):
    """Return the YAML frontmatter of a markdown file as a flat dict.

    Only the simple `key: value` lines the plugin uses are parsed; that is
    enough to check names and flags without a YAML dependency.
    """
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---", 4)
    if end == -1:
        return None
    fields = {}
    for line in text[4:end].splitlines():
        if ":" in line and not line.startswith(" "):
            key, _, value = line.partition(":")
            fields[key.strip()] = value.strip()
    return fields


class PluginManifestTest(unittest.TestCase):
    def setUp(self):
        self.manifest = load_json(PLUGIN_JSON)

    def test_required_and_strict_fields_present(self):
        for key in ("name", "version", "description", "author", "license"):
            self.assertIn(key, self.manifest, f"plugin.json is missing {key}")

    def test_name_is_kebab_case(self):
        self.assertRegex(self.manifest["name"], KEBAB)

    def test_author_has_name(self):
        self.assertIn("name", self.manifest["author"])


class MarketplaceTest(unittest.TestCase):
    def setUp(self):
        self.market = load_json(MARKETPLACE_JSON)
        self.plugin = load_json(PLUGIN_JSON)

    def test_required_fields(self):
        for key in ("name", "owner", "plugins"):
            self.assertIn(key, self.market)
        self.assertIn("name", self.market["owner"])

    def test_single_entry_points_at_this_repository(self):
        self.assertEqual(len(self.market["plugins"]), 1)
        entry = self.market["plugins"][0]
        self.assertEqual(entry["name"], self.plugin["name"])
        self.assertEqual(entry["source"], "./")

    def test_versions_match(self):
        self.assertEqual(self.market["plugins"][0]["version"], self.plugin["version"])


class HooksTest(unittest.TestCase):
    def test_hooks_json_is_well_formed(self):
        hooks = load_json(HOOKS_JSON)
        self.assertIn("hooks", hooks)
        self.assertIsInstance(hooks["hooks"], dict)
        for event, groups in hooks["hooks"].items():
            self.assertIsInstance(groups, list, f"{event} must map to a list")
            for group in groups:
                self.assertIn("hooks", group, f"{event}: each matcher group needs a hooks list")
                for hook in group["hooks"]:
                    self.assertIn("type", hook)
                    if hook["type"] == "command":
                        self.assertIn("command", hook)


class SkillFilesTest(unittest.TestCase):
    def skill_dirs(self):
        if not os.path.isdir(SKILLS_DIR):
            return []
        return sorted(
            d for d in os.listdir(SKILLS_DIR) if os.path.isdir(os.path.join(SKILLS_DIR, d))
        )

    def test_every_skill_has_frontmatter_matching_its_folder(self):
        skills = self.skill_dirs()
        self.assertTrue(skills, "expected at least one skill")
        for name in skills:
            path = os.path.join(SKILLS_DIR, name, "SKILL.md")
            self.assertTrue(os.path.isfile(path), f"{name} has no SKILL.md")
            fm = read_frontmatter(path)
            self.assertIsNotNone(fm, f"{name}/SKILL.md has no frontmatter")
            self.assertEqual(fm.get("name"), name)
            self.assertTrue(fm.get("description"), f"{name} needs a description")

    def test_skill_files_stay_short(self):
        for name in self.skill_dirs():
            path = os.path.join(SKILLS_DIR, name, "SKILL.md")
            with open(path, encoding="utf-8") as fh:
                lines = sum(1 for _ in fh)
            self.assertLessEqual(lines, SKILL_MAX_LINES, f"{name}/SKILL.md is over {SKILL_MAX_LINES} lines")

    def test_conventions_is_not_user_invocable(self):
        fm = read_frontmatter(os.path.join(SKILLS_DIR, "conventions", "SKILL.md"))
        self.assertEqual(fm.get("user-invocable"), "false")


class AgentFilesTest(unittest.TestCase):
    def test_agent_files_have_name_and_description(self):
        if not os.path.isdir(AGENTS_DIR):
            self.skipTest("no agents yet (Milestone 1)")
        for fname in sorted(os.listdir(AGENTS_DIR)):
            if not fname.endswith(".md"):
                continue
            fm = read_frontmatter(os.path.join(AGENTS_DIR, fname))
            self.assertIsNotNone(fm, f"{fname} has no frontmatter")
            self.assertEqual(fm.get("name"), fname[:-3])
            self.assertTrue(fm.get("description"))


if __name__ == "__main__":
    unittest.main()
