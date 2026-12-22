import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import doctor  # noqa: E402
import scan_repo  # noqa: E402

FIXTURES = os.path.join(ROOT, "tests", "fixtures")


class DoctorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = os.path.join(self.tmp.name, "p")
        shutil.copytree(os.path.join(FIXTURES, "web-api"), self.project)
        subprocess.run(["git", "init", "-q", "-b", "feature/x", self.project], check=True, capture_output=True)
        subprocess.run(["git", "-C", self.project, "add", "-A"], check=True, capture_output=True)

    def status(self, name):
        return {n: (s, d) for s, n, d in doctor.run(self.project)}.get(name)

    def test_without_roster_warns(self):
        self.assertEqual(self.status("roster")[0], "WARN")

    def test_deny_rules_missing_then_merged(self):
        scan_repo.apply(self.project, scan_repo.scan(self.project), force=False)
        self.assertEqual(self.status("roster")[0], "PASS")
        self.assertEqual(self.status("agent backend")[0], "PASS")
        with open(os.path.join(self.project, ".crew", "deny-rules.json")) as fh:
            rules = json.load(fh)
        scan_repo.merge_settings(self.project, "project", rules)
        status, detail = self.status("deny rules")
        self.assertEqual(status, "PASS", detail)

    def test_unowned_paths_are_reported(self):
        scan_repo.apply(self.project, scan_repo.scan(self.project), force=False)
        status, detail = self.status("ownership")
        self.assertEqual(status, "WARN")
        self.assertIn("shared/", detail)  # shared/client.ts belongs to neither ui nor backend

    def test_sandbox_state_is_reported(self):
        scan_repo.apply(self.project, scan_repo.scan(self.project), force=False)
        with open(os.path.join(self.project, ".crew", "deny-rules.json")) as fh:
            rules = json.load(fh)
        scan_repo.merge_settings(self.project, "project", rules)
        local = os.path.join(self.project, ".claude", "settings.local.json")
        with open(local, "w") as fh:
            json.dump({"sandbox": {"enabled": False}}, fh)
        self.assertEqual(self.status("sandbox")[0], "WARN")
        with open(local, "w") as fh:
            json.dump({"sandbox": {"enabled": True}}, fh)
        status, detail = self.status("sandbox")
        self.assertEqual(status, "PASS", detail)

    def test_conflicting_allow_rule(self):
        scan_repo.apply(self.project, scan_repo.scan(self.project), force=False)
        os.makedirs(os.path.join(self.project, ".claude"), exist_ok=True)
        with open(os.path.join(self.project, ".claude", "settings.local.json"), "w") as fh:
            json.dump({"permissions": {"allow": ["Bash(docker push *)"]}}, fh)
        status, detail = self.status("allow rules")
        self.assertEqual(status, "WARN")
        self.assertIn("docker push", detail)


if __name__ == "__main__":
    unittest.main()
