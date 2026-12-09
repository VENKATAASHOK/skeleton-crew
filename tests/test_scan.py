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
            self.assertIn(".crew/team.html", written)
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
            self.assertIn("Read(./**/.env)", deny["permissions"]["deny"])

    def test_markdown_and_html_render(self):
        m = scan_repo.scan(os.path.join(FIXTURES, "web-api"))
        md = scan_repo.render_markdown(m)
        self.assertIn("## Proposed roles", md)
        html = scan_repo.render_html(m)
        self.assertIn("crew-ui", html)
        self.assertIn("protected branches", html)


if __name__ == "__main__":
    unittest.main()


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
