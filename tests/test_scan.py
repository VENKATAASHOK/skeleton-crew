import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import crewlib  # noqa: E402
import scan_repo  # noqa: E402

FIXTURES = os.path.join(ROOT, "tests", "fixtures")


class ScanTests(unittest.TestCase):
    def test_web_api_roles(self):
        m = scan_repo.scan(os.path.join(FIXTURES, "web-api"))
        roles = m["roles"]
        self.assertEqual(set(roles), {"ui", "backend", "tester", "reviewer"})
        self.assertEqual(roles["ui"]["owns"], ["ui/**"])
        self.assertEqual(roles["backend"]["owns"], ["api/**"])
        self.assertIn("cd ui && npm run test", roles["ui"]["checks"])
        self.assertIn("cd api && python -m pytest -q", roles["backend"]["checks"])
        self.assertIn("skeleton-crew:stack-react-typescript", roles["ui"]["skills"])
        self.assertIn("skeleton-crew:stack-fastapi", roles["backend"]["skills"])
        self.assertIn("ui/package.json", roles["ui"]["evidence"])

    def test_web_api_gates(self):
        m = scan_repo.scan(os.path.join(FIXTURES, "web-api"))
        self.assertIn("main", m["protected_branches"])
        self.assertIn(".github/workflows/deploy.yml", m["protected_evidence"]["main"])
        reasons = {b["reason"] for b in m["blocked_commands"]}
        self.assertIn("docker push", reasons)
        self.assertIn("**/.env", m["deny_read"])
        self.assertEqual(m["secrets_found"]["**/.env"], [".env"])  # .env.example is not a secret
        self.assertIn("**/*.test.*", m["test_paths"])
        contracts = {c["path"] for c in m["contracts"]}
        self.assertIn("shared/client.ts", contracts)

    def test_infra_data_roles(self):
        m = scan_repo.scan(os.path.join(FIXTURES, "infra-data"))
        roles = m["roles"]
        self.assertEqual(set(roles), {"infra", "data", "tester", "reviewer"})
        self.assertIn("infra/**", roles["infra"]["owns"])
        self.assertIn("bitbucket-pipelines.yml", roles["infra"]["owns"])
        self.assertIn("data/migrations/**", roles["data"]["owns"])
        self.assertIn("skeleton-crew:stack-pulumi", roles["infra"]["skills"])
        self.assertIn("skeleton-crew:stack-sql-migrations", roles["data"]["skills"])

    def test_infra_data_gates(self):
        m = scan_repo.scan(os.path.join(FIXTURES, "infra-data"))
        self.assertIn("master", m["protected_branches"])
        self.assertIn("bitbucket-pipelines.yml", m["protected_evidence"]["master"])
        self.assertNotIn("mainline/*", m["protected_evidence"])  # lint only, no deploy
        reasons = {b["reason"] for b in m["blocked_commands"]}
        self.assertTrue({"pulumi", "flyway"} <= reasons)
        pulumi = next(b for b in m["blocked_commands"] if b["reason"] == "pulumi")
        self.assertIn("scripts/deploy.sh", pulumi["evidence"])
        self.assertIn("infra/Pulumi.prod.yaml", m["deny_read"])

    def test_empty_repo(self):
        m = scan_repo.scan(os.path.join(FIXTURES, "empty"))
        self.assertEqual(set(m["roles"]), {"builder", "tester", "reviewer"})
        self.assertEqual(m["roles"]["builder"]["owns"], ["**"])
        m2 = scan_repo.scan(os.path.join(FIXTURES, "empty"), forced_roles=["backend", "ui"])
        self.assertEqual(set(m2["roles"]), {"backend", "ui", "tester", "reviewer"})

    def test_roster_from_map_is_valid(self):
        for name in ("web-api", "infra-data", "empty"):
            m = scan_repo.scan(os.path.join(FIXTURES, name))
            roster = scan_repo.roster_from_map(m)
            self.assertEqual(crewlib.validate_roster(roster), [], name)
            json.dumps(roster)

    def test_apply_writes_files_and_preserves_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = os.path.join(tmp, "p")
            shutil.copytree(os.path.join(FIXTURES, "web-api"), project)
            m = scan_repo.scan(project)
            written = scan_repo.apply(project, m, force=False)
            self.assertIn(".crew/roster.json", written)
            self.assertIn(".claude/agents/crew-backend.md", written)
            self.assertIn(".crew/policy.html", written)
            agent = os.path.join(project, ".claude", "agents", "crew-backend.md")
            with open(agent) as fh:
                text = fh.read()
            self.assertTrue(text.startswith("---\nname: crew-backend\n"))
            self.assertIn("skeleton-crew:stack-fastapi", text)
            self.assertIn("Paths you own: `api/**`", text)
            # user edit outside the managed block survives a re-apply
            with open(agent, "a") as fh:
                fh.write("\nMY NOTE\n")
            with self.assertRaises(SystemExit):
                scan_repo.apply(project, m, force=False)
            scan_repo.apply(project, m, force=True)
            with open(agent) as fh:
                self.assertIn("MY NOTE", fh.read())
            deny = json.load(open(os.path.join(project, ".crew", "deny-rules.json")))
            self.assertIn("Bash(docker push *)", deny["permissions"]["deny"])
            rules = deny["permissions"]["deny"]
            self.assertIn("Read(**/.env)", rules)
            self.assertIn("Bash(git push * main)", rules)
            self.assertIn("Bash(gh pr merge *)", rules)
            # the example carve-out must come after the glob it carves out of
            self.assertLess(rules.index("Read(**/.env.*)"), rules.index("Read(!**/*.example)"))

    def test_markdown_and_html_render(self):
        m = scan_repo.scan(os.path.join(FIXTURES, "web-api"))
        md = scan_repo.render_markdown(m)
        self.assertIn("## Gates", md)
        self.assertIn("## Roles", md)
        self.assertLess(md.index("## Gates"), md.index("## Roles"))
        html = scan_repo.render_html(m)
        self.assertIn("crew-ui", html)
        self.assertIn("protected branches", html)


class PolicyTests(unittest.TestCase):
    """What the scan derives beyond roles: runnable deploy entry points and native rules."""

    def make(self, files):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for rel, text in files.items():
            path = os.path.join(tmp.name, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(text)
        return tmp.name

    def test_deploy_script_is_blocked_by_path(self):
        m = scan_repo.scan(os.path.join(FIXTURES, "infra-data"))
        self.assertEqual([s["path"] for s in m["blocked_scripts"]], ["scripts/deploy.sh"])
        roster = scan_repo.roster_from_map(m)
        self.assertEqual(roster["blocked_scripts"], ["scripts/deploy.sh"])
        rules = scan_repo.deny_rules_from_map(m)["permissions"]["deny"]
        self.assertIn("Bash(./scripts/deploy.sh *)", rules)
        self.assertIn("Bash(bash scripts/deploy.sh *)", rules)
        self.assertIn("Bash(pulumi up *)", rules)
        self.assertIn("Read(/infra/Pulumi.prod.yaml)", rules)  # exact path, anchored at the project root

    def test_make_targets_and_package_scripts(self):
        project = self.make({
            "Makefile": "test:\n\tpytest\n\ndeploy: build\n\tterraform apply -auto-approve\n",
            "package.json": json.dumps({"scripts": {"test": "vitest", "release": "npm publish", "ship:prod": "vercel deploy --prod"}}),
            "pnpm-lock.yaml": "",
            "packages/web/package.json": json.dumps({"dependencies": {"react": "18"}, "scripts": {"test": "vitest"}}),
        })
        m = scan_repo.scan(project)
        reasons = [b["reason"] for b in m["blocked_commands"]]
        self.assertTrue(any(r.startswith("make deploy") for r in reasons), reasons)
        self.assertTrue(any(r.startswith("package script release") for r in reasons), reasons)
        self.assertFalse(any(r.startswith("make test") for r in reasons), reasons)
        rules = scan_repo.deny_rules_from_map(m)["permissions"]["deny"]
        self.assertIn("Bash(make deploy *)", rules)
        self.assertIn("Bash(pnpm run release *)", rules)
        # the lockfile at the root decides the runner for a nested package
        self.assertIn("cd packages/web && pnpm run test", m["roles"]["ui"]["checks"])

    def test_single_package_is_a_builder_not_a_backend(self):
        project = self.make({"pyproject.toml": "[project]\nname='tool'\n", "tool/cli.py": "", "tests/test_cli.py": ""})
        m = scan_repo.scan(project)
        self.assertTrue(m["single_package"])
        self.assertEqual(set(m["roles"]), {"builder", "tester", "reviewer"})
        self.assertEqual(m["roles"]["builder"]["agent"], "crew-builder")
        self.assertIn("one package", scan_repo.render_markdown(m))
        service = self.make({"pyproject.toml": "[project]\ndependencies=['fastapi']\n"})
        self.assertIn("backend", scan_repo.scan(service)["roles"])

    def test_fixture_directories_are_not_evidence(self):
        project = self.make({
            "go.mod": "module x\n",
            "tests/fixtures/app/package.json": json.dumps({"dependencies": {"react": "18"}}),
            "tests/fixtures/app/deploy.sh": "pulumi up --yes\n",
        })
        m = scan_repo.scan(project)
        self.assertEqual([c["dir"] for c in m["components"]], [""])
        self.assertEqual(m["blocked_scripts"], [])

    def test_merge_settings_keeps_existing_and_is_idempotent(self):
        project = self.make({".claude/settings.json": json.dumps({"permissions": {"allow": ["Bash(ls *)"], "deny": ["Bash(gh pr merge *)"]}, "env": {"A": "1"}})})
        rules = {"permissions": {"deny": ["Bash(gh pr merge *)", "Read(**/.env)"]}}
        path, added = scan_repo.merge_settings(project, "project", rules)
        self.assertEqual((path, added), (".claude/settings.json", 1))
        data = json.load(open(os.path.join(project, ".claude", "settings.json")))
        self.assertEqual(data["permissions"]["deny"], ["Bash(gh pr merge *)", "Read(**/.env)"])
        self.assertEqual(data["permissions"]["allow"], ["Bash(ls *)"])
        self.assertEqual(data["env"], {"A": "1"})
        self.assertEqual(scan_repo.merge_settings(project, "project", rules)[1], 0)
        self.assertEqual(scan_repo.merge_settings(project, "local", rules), (".claude/settings.local.json", 2))
        with open(os.path.join(project, ".claude", "settings.json"), "w") as fh:
            fh.write("{broken")
        with self.assertRaises(SystemExit):
            scan_repo.merge_settings(project, "project", rules)

    def test_generated_roster_leaves_examples_readable(self):
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import guard
        project = os.path.join(FIXTURES, "web-api")
        roster = scan_repo.roster_from_map(scan_repo.scan(project))
        read = lambda rel: guard.decide({"tool_name": "Read", "tool_input": {"file_path": os.path.join(project, rel)}}, roster, project)[0]
        self.assertFalse(read(".env"))
        self.assertTrue(read(".env.example"))


class NestedTests(unittest.TestCase):
    def setUp(self):
        self.m = scan_repo.scan(os.path.join(FIXTURES, "nested"))

    def test_nested_components_do_not_overlap(self):
        roles = self.m["roles"]
        self.assertEqual(set(roles), {"infra", "backend", "data", "ui", "tester", "reviewer"})
        infra = roles["infra"]["owns"]
        self.assertIn("platforms/sim/*", infra)
        self.assertIn("platforms/sim/infra/**", infra)
        self.assertNotIn("platforms/sim/**", infra)
        self.assertEqual(roles["backend"]["owns"], ["platforms/sim/api/*", "platforms/sim/api/app/**"])
        self.assertEqual(roles["data"]["owns"], ["platforms/sim/api/migrations/**"])
        self.assertEqual(roles["ui"]["owns"], ["platforms/sim/ui/**"])
        roster = scan_repo.roster_from_map(self.m)
        self.assertEqual(crewlib.validate_roster(roster), [])

    def test_quoted_bitbucket_branch_with_blank_lines(self):
        self.assertIn("master", self.m["protected_evidence"])
        self.assertIn("bitbucket-pipelines.yml", self.m["protected_evidence"]["master"])
        self.assertNotIn("mainline/gsl-path2", self.m["protected_evidence"])

    def test_secret_detection_is_specific(self):
        deny = self.m["deny_read"]
        self.assertIn("platforms/sim/infra/Pulumi.prod.yaml", deny)
        self.assertNotIn("platforms/sim/infra/Pulumi.dev.yaml", deny)
        self.assertFalse(any("mfa_secret" in d for d in deny))
        self.assertFalse(any(d.startswith("**/*secret") for d in deny))


if __name__ == "__main__":
    unittest.main()
