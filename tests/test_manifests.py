import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def frontmatter(path):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    assert text.startswith("---\n"), path
    head = text.split("---\n", 2)[1]
    fields = {}
    for line in head.splitlines():
        if ":" in line and not line.startswith(" "):
            k, v = line.split(":", 1)
            fields[k.strip()] = v.strip()
    return fields, text


class ManifestTests(unittest.TestCase):
    def test_plugin_manifest(self):
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json")) as fh:
            m = json.load(fh)
        for key in ("name", "version", "description", "author", "license"):
            self.assertIn(key, m)
        self.assertEqual(m["name"], "skeleton-crew")
        self.assertIn("name", m["author"])

    def test_marketplace(self):
        with open(os.path.join(ROOT, ".claude-plugin", "marketplace.json")) as fh:
            m = json.load(fh)
        self.assertEqual(m["plugins"][0]["source"], "./")
        self.assertEqual(m["plugins"][0]["name"], "skeleton-crew")

    def test_hooks(self):
        with open(os.path.join(ROOT, "hooks", "hooks.json")) as fh:
            h = json.load(fh)
        pre = h["hooks"]["PreToolUse"]
        self.assertEqual(len(pre), 2)
        # A matcher made only of names and | is a list of exact tool names. Anything else is
        # an unanchored regex, so the two kinds must stay in separate entries.
        self.assertRegex(pre[0]["matcher"], r"^[A-Za-z|]+$")
        for tool in ("Bash", "Edit", "Write", "MultiEdit", "NotebookEdit", "Read", "Grep"):
            self.assertIn(tool, pre[0]["matcher"].split("|"))
        self.assertTrue(re.search(pre[1]["matcher"], "mcp__github__merge_pull_request"))
        self.assertFalse(re.search(pre[1]["matcher"], "Bash"))
        for entry in pre:
            self.assertEqual(entry["hooks"][0]["args"], ["${CLAUDE_PLUGIN_ROOT}/scripts/guard.py"])
        for event in ("SubagentStart", "SubagentStop", "TeammateIdle"):
            entries = h["hooks"][event]
            self.assertEqual(len(entries), 1)
            self.assertNotIn("matcher", entries[0])  # TeammateIdle takes none; the script filters the others
            self.assertEqual(entries[0]["hooks"][0]["args"], ["${CLAUDE_PLUGIN_ROOT}/scripts/events.py"])

    def test_skills(self):
        skills_dir = os.path.join(ROOT, "skills")
        names = os.listdir(skills_dir)
        self.assertIn("init", names)
        self.assertIn("doctor", names)
        for name in names:
            path = os.path.join(skills_dir, name, "SKILL.md")
            self.assertTrue(os.path.isfile(path), name)
            fields, text = frontmatter(path)
            self.assertEqual(fields.get("name"), name)
            self.assertIn("description", fields)
            self.assertLess(len(text.splitlines()), 500, name)
            if name.startswith("stack-"):
                self.assertEqual(fields.get("user-invocable"), "false", name)

    def test_agent_templates(self):
        for kind in ("builder", "tester", "reviewer"):
            path = os.path.join(ROOT, "templates", "agents", f"{kind}.md")
            fields, text = frontmatter(path)
            self.assertEqual(fields.get("name"), "{{AGENT}}")
            self.assertIn("{{MANAGED}}", text)
            self.assertIn("tools", fields)

    def test_run_skill(self):
        fields, text = frontmatter(os.path.join(ROOT, "skills", "run", "SKILL.md"))
        self.assertEqual(fields["name"], "run")
        self.assertIn("crew.py", fields["allowed-tools"])
        for command in ("start", "brief", "task add", "plan", "approve", "task release", "board", "close"):
            self.assertIn(command, text)

    def test_scripts_are_stdlib_only(self):
        allowed = set("argparse glob json os re shlex subprocess sys time traceback typing html tempfile shutil unittest contextlib hashlib fcntl stat".split())
        for name in os.listdir(os.path.join(ROOT, "scripts")):
            if not name.endswith(".py"):
                continue
            with open(os.path.join(ROOT, "scripts", name)) as fh:
                for line in fh:
                    m = re.match(r"^\s*(?:from|import)\s+([\w.]+)", line)
                    if m:
                        mod = m.group(1).split(".")[0]
                        self.assertIn(mod, allowed | {"crewlib", "shellparse", "crew", "guard", "report", "__future__"}, f"{name}: {mod}")


if __name__ == "__main__":
    unittest.main()
