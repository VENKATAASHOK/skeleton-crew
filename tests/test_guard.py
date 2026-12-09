import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import crewlib  # noqa: E402
import guard  # noqa: E402

ROSTER = {
    "version": 1,
    "protected_branches": ["main", "master", "release/*"],
    "agents_may_commit": True,
    "agents_may_push": True,
    "builders_may_edit_tests": False,
    "blocked_commands": [r"\bpulumi\s+(up|destroy)\b", r"\bdocker\s+push\b"],
    "deny_read": ["**/.env", "**/*.pem", "infra/Pulumi.*.yaml"],
    "test_paths": ["**/tests/**", "**/*.test.*"],
    "roles": {
        "backend": {"agent": "crew-backend", "owns": ["api/**"]},
        "ui": {"agent": "crew-ui", "owns": ["ui/**"]},
        "tester": {"agent": "crew-tester"},
        "reviewer": {"agent": "crew-reviewer"},
    },
}


def bash(command, agent=None):
    d = {"tool_name": "Bash", "tool_input": {"command": command}}
    if agent:
        d["agent_type"] = agent
    return d


def edit(tool, path, agent=None):
    d = {"tool_name": tool, "tool_input": {"file_path": path}}
    if agent:
        d["agent_type"] = agent
    return d


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = self.tmp.name
        os.makedirs(os.path.join(self.project, ".git"))
        self.set_branch("feature/x")
        os.makedirs(os.path.join(self.project, "api", "tests"))
        os.makedirs(os.path.join(self.project, "ui"))
        with open(os.path.join(self.project, "api", "tests", "test_old.py"), "w") as fh:
            fh.write("def test_x(): pass\n")

    def tearDown(self):
        self.tmp.cleanup()

    def set_branch(self, name):
        with open(os.path.join(self.project, ".git", "HEAD"), "w") as fh:
            fh.write(f"ref: refs/heads/{name}\n")

    def decide(self, hook_input, roster=ROSTER):
        return guard.decide(hook_input, roster, self.project)

    def abs_(self, rel):
        return os.path.join(self.project, rel)

    # --- protected branches and merging
    def test_push_to_main_denied(self):
        ok, rule, _ = self.decide(bash("git push origin main"))
        self.assertFalse(ok); self.assertEqual(rule, "protected-branch")

    def test_push_head_to_main_denied(self):
        ok, rule, _ = self.decide(bash("git push origin HEAD:main"))
        self.assertFalse(ok); self.assertEqual(rule, "protected-branch")

    def test_push_feature_allowed(self):
        self.assertTrue(self.decide(bash("git push -u origin feature/x"))[0])

    def test_push_release_glob_denied(self):
        ok, rule, _ = self.decide(bash("git push origin release/1.2"))
        self.assertFalse(ok); self.assertEqual(rule, "protected-branch")

    def test_bare_push_on_protected_branch_denied(self):
        self.set_branch("main")
        ok, rule, _ = self.decide(bash("git push"))
        self.assertFalse(ok); self.assertEqual(rule, "protected-branch")

    def test_bare_push_on_feature_allowed(self):
        self.assertTrue(self.decide(bash("git push"))[0])

    def test_force_push_denied(self):
        for cmd in ("git push --force origin feature/x", "git push -f", "git push --force-with-lease origin feature/x"):
            ok, rule, _ = self.decide(bash(cmd))
            self.assertFalse(ok, cmd); self.assertEqual(rule, "no-force-push", cmd)

    def test_merge_on_protected_denied(self):
        self.set_branch("main")
        ok, rule, _ = self.decide(bash("git merge feature/x"))
        self.assertFalse(ok); self.assertEqual(rule, "no-merge")

    def test_checkout_then_merge_denied(self):
        ok, rule, _ = self.decide(bash("git checkout main && git merge feature/x"))
        self.assertFalse(ok); self.assertEqual(rule, "no-merge")

    def test_merge_on_feature_allowed(self):
        self.assertTrue(self.decide(bash("git merge origin/main"))[0])

    def test_gh_pr_merge_denied(self):
        ok, rule, _ = self.decide(bash("gh pr merge 12 --squash"))
        self.assertFalse(ok); self.assertEqual(rule, "no-merge")

    def test_delete_protected_branch_denied(self):
        self.assertFalse(self.decide(bash("git push origin --delete main"))[0])
        self.assertFalse(self.decide(bash("git branch -D master"))[0])

    def test_defaults_without_roster_protect_main(self):
        roster = crewlib.load_roster(self.project)
        ok, rule, _ = guard.decide(bash("git push origin main"), roster, self.project)
        self.assertFalse(ok); self.assertEqual(rule, "protected-branch")
        self.assertTrue(guard.decide(edit("Edit", self.abs_("anything.py"), "crew-backend"), roster, self.project)[0])

    # --- commit and push policy
    def test_commit_policy(self):
        roster = dict(ROSTER, agents_may_commit=False)
        ok, rule, _ = guard.decide(bash("git commit -m x", "crew-backend"), roster, self.project)
        self.assertFalse(ok); self.assertEqual(rule, "commit-policy")
        self.assertTrue(guard.decide(bash("git status"), roster, self.project)[0])

    def test_no_verify_denied(self):
        ok, rule, _ = self.decide(bash("git commit --no-verify -m x"))
        self.assertFalse(ok); self.assertEqual(rule, "no-verify")

    # --- blocked commands and secrets
    def test_blocked_command(self):
        ok, rule, _ = self.decide(bash("cd infra && pulumi up --yes"))
        self.assertFalse(ok); self.assertEqual(rule, "blocked-command")
        self.assertTrue(self.decide(bash("pulumi preview"))[0])

    def test_deny_read_tool(self):
        ok, rule, _ = self.decide(edit("Read", self.abs_(".env")))
        self.assertFalse(ok); self.assertEqual(rule, "deny-read")
        self.assertFalse(self.decide(edit("Read", self.abs_("infra/Pulumi.prod.yaml")))[0])
        self.assertTrue(self.decide(edit("Read", self.abs_(".env.example")))[0])

    def test_deny_read_bash(self):
        ok, rule, _ = self.decide(bash("cat api/.env | head"))
        self.assertFalse(ok); self.assertEqual(rule, "deny-read")
        self.assertFalse(self.decide(bash("cp certs/server.pem /tmp/x"))[0])

    # --- human-only files
    def test_agent_cannot_edit_roster(self):
        ok, rule, _ = self.decide(edit("Edit", self.abs_(".crew/roster.json"), "crew-backend"))
        self.assertFalse(ok); self.assertEqual(rule, "human-only")
        self.assertFalse(self.decide(bash("echo x > .crew/roster.json", "crew-backend"))[0])
        self.assertFalse(self.decide(edit("Write", self.abs_(".claude/settings.local.json"), "Explore"))[0])

    def test_lead_can_edit_roster(self):
        self.assertTrue(self.decide(edit("Edit", self.abs_(".crew/roster.json")))[0])

    # --- role rules
    def test_builder_ownership(self):
        self.assertTrue(self.decide(edit("Edit", self.abs_("api/app/main.py"), "crew-backend"))[0])
        ok, rule, _ = self.decide(edit("Edit", self.abs_("ui/src/App.tsx"), "crew-backend"))
        self.assertFalse(ok); self.assertEqual(rule, "ownership")
        self.assertTrue(self.decide(edit("Write", self.abs_(".crew/work/notes.md"), "crew-backend"))[0])

    def test_namespaced_agent_type_matches(self):
        self.assertFalse(self.decide(edit("Edit", self.abs_("ui/src/App.tsx"), "some-plugin:crew-backend"))[0])

    def test_unknown_agent_not_restricted_by_ownership(self):
        self.assertTrue(self.decide(edit("Edit", self.abs_("ui/src/App.tsx"), "Explore"))[0])

    def test_builder_bash_rm_outside_ownership(self):
        ok, rule, _ = self.decide(bash("rm -rf ui/src", "crew-backend"))
        self.assertFalse(ok); self.assertEqual(rule, "ownership")
        self.assertTrue(self.decide(bash("rm api/app/tmp.py", "crew-backend"))[0])

    def test_tester_tests_only(self):
        self.assertTrue(self.decide(edit("Edit", self.abs_("api/tests/test_old.py"), "crew-tester"))[0])
        ok, rule, _ = self.decide(edit("Edit", self.abs_("api/app/main.py"), "crew-tester"))
        self.assertFalse(ok); self.assertEqual(rule, "tests-only")

    def test_reviewer_read_only(self):
        ok, rule, _ = self.decide(edit("Edit", self.abs_("api/app/main.py"), "crew-reviewer"))
        self.assertFalse(ok); self.assertEqual(rule, "reviewer-read-only")
        self.assertTrue(self.decide(edit("Read", self.abs_("api/app/main.py"), "crew-reviewer"))[0])
        self.assertTrue(self.decide(bash("git diff main...HEAD", "crew-reviewer"))[0])

    def test_test_integrity(self):
        ok, rule, _ = self.decide(edit("Edit", self.abs_("api/tests/test_old.py"), "crew-backend"))
        self.assertFalse(ok); self.assertEqual(rule, "test-integrity")
        self.assertTrue(self.decide(edit("Write", self.abs_("api/tests/test_new.py"), "crew-backend"))[0])
        ok, rule, _ = self.decide(bash("rm api/tests/test_old.py", "crew-backend"))
        self.assertFalse(ok); self.assertEqual(rule, "test-integrity")
        roster = dict(ROSTER, builders_may_edit_tests=True)
        self.assertTrue(guard.decide(edit("Edit", self.abs_("api/tests/test_old.py"), "crew-backend"), roster, self.project)[0])

    # --- failure modes
    def test_safety_rule_error_fails_closed(self):
        bad = dict(ROSTER, blocked_commands=["("])  # invalid regex raises inside a safety rule
        ok, rule, _ = guard.decide(bash("ls"), bad, self.project)
        self.assertFalse(ok); self.assertEqual(rule, "guard-error")

    def test_role_rule_error_fails_open(self):
        bad = dict(ROSTER, roles={"backend": {"agent": "crew-backend", "owns": None}})
        self.assertTrue(guard.decide(edit("Edit", self.abs_("x.py"), "crew-backend"), bad, self.project)[0])

    def test_glob_matching(self):
        self.assertTrue(crewlib.glob_match("**/.env", ".env"))
        self.assertTrue(crewlib.glob_match("**/.env", "a/b/.env"))
        self.assertTrue(crewlib.glob_match(".env", "a/.env"))
        self.assertTrue(crewlib.glob_match("api/**", "api/x/y.py"))
        self.assertFalse(crewlib.glob_match("api/**", "apix/y.py"))
        self.assertTrue(crewlib.glob_match("**/*.test.*", "ui/src/App.test.tsx"))
        self.assertTrue(crewlib.glob_match("release/*", "release/1.2"))

    def test_validate_roster_overlap(self):
        bad = dict(ROSTER, roles={"a": {"agent": "crew-a", "owns": ["api/**"]}, "b": {"agent": "crew-b", "owns": ["api/db/**"]}})
        problems = crewlib.validate_roster(bad)
        self.assertTrue(any("overlap" in p for p in problems))
        self.assertEqual(crewlib.validate_roster(ROSTER), [])

    def test_cli_output_shape(self):
        import json
        import subprocess
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git push origin main"}, "cwd": self.project})
        out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "guard.py")], input=payload.encode(), capture_output=True)
        self.assertEqual(out.returncode, 0)
        data = json.loads(out.stdout.decode())
        self.assertEqual(data["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("protected", data["hookSpecificOutput"]["permissionDecisionReason"])


if __name__ == "__main__":
    unittest.main()
