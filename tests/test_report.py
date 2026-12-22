import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crew  # noqa: E402
import crewlib  # noqa: E402
import guard  # noqa: E402
import report  # noqa: E402
from test_crew import ANA, LEAD, UMA, CrewCase  # noqa: E402

REX = {"role": "reviewer", "name": "crew-reviewer", "agent_id": "a-rex", "agent_type": "crew-reviewer"}


class ReviewCase(CrewCase):
    def with_review(self):
        crew.start(self.project, LEAD, "add a health endpoint")
        crew.set_brief(self.project, LEAD, "GET /health returns ok")
        crew.add_task(self.project, LEAD, self.roster, {"title": "endpoint", "role": "backend", "files": "api/app/**"})
        crew.add_task(self.project, LEAD, self.roster, {"title": "review", "role": "reviewer", "depends_on": "T1"})
        crew.plan(self.project, LEAD, self.roster)
        crew.approve(self.project, LEAD)
        self.touch("api/ok")
        crew.task_claim(self.project, ANA, self.roster, "T1")
        crew.task_done(self.project, ANA, self.roster, "T1", "added the route")
        crew.task_claim(self.project, REX, self.roster, "T2")


class ReviewRoundTests(ReviewCase):
    def test_a_review_needs_a_verdict_findings_and_the_reviewer(self):
        self.with_review()
        with self.assertRaisesRegex(crew.CrewError, "verdict"):
            crew.task_done(self.project, REX, self.roster, "T2", "looks fine")
        with self.assertRaisesRegex(crew.CrewError, "findings"):
            crew.task_done(self.project, REX, self.roster, "T2", "", "approve")
        with self.assertRaisesRegex(crew.CrewError, "Only the reviewer"):
            crew.task_done(self.project, LEAD, self.roster, "T2", "fine", "approve")
        self.assertEqual(self.run_state()["tasks"]["T2"]["state"], "claimed")
        self.assertEqual(self.run_state().get("reviews", []), [])

    def test_verdict_is_refused_on_other_tasks(self):
        crew.start(self.project, LEAD, "x")
        crew.set_brief(self.project, LEAD, "b")
        crew.add_task(self.project, LEAD, self.roster, {"title": "endpoint", "role": "backend", "files": "api/app/**"})
        crew.plan(self.project, LEAD, self.roster)
        crew.approve(self.project, LEAD)
        crew.task_claim(self.project, ANA, self.roster, "T1")
        with self.assertRaisesRegex(crew.CrewError, "review tasks only"):
            crew.task_done(self.project, ANA, self.roster, "T1", "", "approve")

    def test_changes_reopens_the_review_behind_the_follow_up(self):
        self.with_review()
        task = crew.task_done(self.project, REX, self.roster, "T2", "the route has no test", "changes")
        self.assertEqual(task["verdict"], "changes")
        run = self.run_state()
        self.assertEqual(run["tasks"]["T2"]["state"], "todo")
        self.assertIn("asked for changes", crew.review_status(run))
        fix = crew.add_task(self.project, LEAD, self.roster, {"title": "fix", "role": "backend", "files": "api/app/**"})
        self.assertIn(fix, self.run_state()["tasks"]["T2"]["depends_on"])
        with self.assertRaisesRegex(crew.CrewError, "waits for"):
            crew.task_claim(self.project, REX, self.roster, "T2")
        crew.task_claim(self.project, ANA, self.roster, fix)
        crew.task_done(self.project, ANA, self.roster, fix)
        crew.task_claim(self.project, REX, self.roster, "T2")
        crew.task_done(self.project, REX, self.roster, "T2", "test added, fine now", "approve")
        run = self.run_state()
        self.assertEqual(run["tasks"]["T2"]["state"], "done")
        self.assertEqual([r["verdict"] for r in run["reviews"]], ["changes", "approve"])
        self.assertIn("approved by crew-reviewer after 2 rounds", crew.review_status(run))
        self.assertIn("Review: review approved", crew.board_text(run))

    def test_status_without_a_review(self):
        self.planned()
        self.assertIn("no review task", crew.review_status(self.run_state()))


class ReportTests(ReviewCase):
    def edit(self, rel, agent=ANA):
        return {"tool_name": "Edit", "tool_input": {"file_path": os.path.join(self.project, rel)}, "cwd": self.project,
                "agent_type": agent["agent_type"], "agent_id": agent["agent_id"]}

    def run_guard(self, data):
        env = dict(os.environ, CLAUDE_PROJECT_DIR=self.project)
        return subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "guard.py")], input=json.dumps(data), capture_output=True, text=True, env=env)

    def test_report_shows_tasks_checks_review_denials_and_edits(self):
        crew.start(self.project, LEAD, "add <b>health</b> endpoint")
        crew.set_brief(self.project, LEAD, "GET /health returns ok")
        crew.add_task(self.project, LEAD, self.roster, {"title": "endpoint", "role": "backend", "files": "api/app/**"})
        crew.add_task(self.project, LEAD, self.roster, {"title": "badge", "role": "ui", "files": "ui/src/**"})
        crew.add_task(self.project, LEAD, self.roster, {"title": "review", "role": "reviewer", "depends_on": ["T1", "T2"]})
        crew.plan(self.project, LEAD, self.roster)
        self.assertIn("plan-gate", self.run_guard(self.edit("api/app/main.py")).stdout)
        crew.approve(self.project, LEAD)
        crew.task_claim(self.project, ANA, self.roster, "T1")
        self.assertEqual(self.run_guard(self.edit("api/app/main.py")).stdout, "")
        self.assertIn("ownership", self.run_guard(self.edit("ui/src/App.tsx")).stdout)
        with self.assertRaises(crew.CrewError):
            crew.task_done(self.project, ANA, self.roster, "T1")  # api/ok is missing
        self.touch("api/ok")
        crew.task_done(self.project, ANA, self.roster, "T1", "added <script>alert(1)</script>")
        crew.task_claim(self.project, UMA, self.roster, "T2")
        crew.task_done(self.project, UMA, self.roster, "T2")
        crew.task_claim(self.project, REX, self.roster, "T3")
        crew.task_done(self.project, REX, self.roster, "T3", "read the diff; fine", "approve")
        run_id = self.run_state()["id"]
        crew.close(self.project, LEAD)
        path = report.write(self.project, run_id)
        self.assertEqual(path, os.path.join(self.project, ".crew", "runs", run_id, "report.html"))
        page = open(path).read()
        self.assertIn("add &lt;b&gt;health&lt;/b&gt; endpoint", page)
        self.assertNotIn("<script>", page)
        self.assertIn("3 / 3", page)
        self.assertIn("done, checks passed", page)
        self.assertIn("done, unverified: no checks", page)   # the ui role has no checks
        self.assertIn("Checks failed 1 time before", page)
        self.assertIn("approved by crew-reviewer", page)
        self.assertIn("<code>plan-gate</code>", page)
        self.assertIn("<code>ownership</code>", page)
        self.assertIn("<code>api/app/main.py</code>", page)   # the allowed edit, under the member
        self.assertNotIn("http", page.replace("http-equiv", ""))  # self-contained: no outside resources

    def test_log_parsing_keeps_to_the_run(self):
        self.planned()
        run = self.run_state()
        with open(os.path.join(self.project, ".crew", "guard.log"), "w") as fh:
            fh.write("2020-01-01T00:00:00 DENY rule=ownership agent=old role=ui agent_id=a1 tool=Edit reason=before the run\n")
            fh.write(f"{run['created']} DENY rule=claimed agent=ui-dev role=ui agent_id=a2 tool=Bash reason='x' is claimed by y role=z\n")
            fh.write(f"{run['created']} DENY rule=no-push agent=main role=None agent_id=None tool=Bash reason=pushes are blocked\n")
            fh.write(f"{run['created']} EDIT run=other agent=a role=ui agent_id=a2 tool=Edit path=ui/a.ts\n")
            fh.write(f"{run['created']} EDIT run={run['id']} agent=a role=ui agent_id=a2 tool=Write path=ui/my file.ts\n")
            fh.write("garbage line\n")
        log = report.read_log(self.project, run)
        self.assertEqual([d["rule"] for d in log["denials"]], ["claimed", "no-push"])
        self.assertEqual(log["denials"][0]["reason"], "'x' is claimed by y role=z")
        self.assertEqual([x["path"] for x in log["edits"]], ["ui/my file.ts"])

    def test_open_run_empty_run_and_missing_run(self):
        with self.assertRaises(ValueError):
            report.write(self.project)
        crew.start(self.project, LEAD, "nothing yet")
        page = open(report.write(self.project)).read()
        self.assertIn("still open", page)
        self.assertIn("never approved", page)
        self.assertIn("No tasks were planned", page)
        with self.assertRaises(ValueError):
            report.write(self.project, "../../etc")

    def test_command_line(self):
        self.planned()
        env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
        out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "crew.py"), "report"], cwd=self.project, capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("report.html", out.stdout)
        out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "crew.py"), "close"], cwd=self.project, capture_output=True, text=True, env=env)
        self.assertIn("Report written", out.stdout)
        self.assertIn("Not reviewed", out.stdout)

    def test_report_needs_no_caller_ticket(self):
        self.planned()
        hook = {"tool_name": "Bash", "tool_input": {"command": ".crew/crew report"}, "cwd": self.project, "agent_type": "crew-backend", "agent_id": "a-ana"}
        self.assertTrue(guard.decide(hook, self.roster, self.project)[0])
        guard.leave_tickets(hook, self.roster, self.project)
        tickets = crewlib.tickets_dir(self.project)
        self.assertFalse(os.path.isdir(tickets) and os.listdir(tickets))


if __name__ == "__main__":
    unittest.main()
