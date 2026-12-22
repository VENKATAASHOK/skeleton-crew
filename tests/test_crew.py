import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import crew  # noqa: E402
import crewlib  # noqa: E402
import guard  # noqa: E402

ROSTER = {
    "version": 1,
    "protected_branches": ["main"],
    "test_paths": ["**/tests/**"],
    "roles": {
        "backend": {"agent": "crew-backend", "owns": ["api/**"], "checks": ["test -f api/ok"]},
        "ui": {"agent": "crew-ui", "owns": ["ui/**"]},
        "tester": {"agent": "crew-tester"},
        "reviewer": {"agent": "crew-reviewer"},
    },
}
LEAD = dict(crew.HUMAN)
ANA = {"role": "backend", "name": "crew-backend", "agent_id": "a-ana", "agent_type": "crew-backend"}
BEN = {"role": "backend", "name": "crew-backend", "agent_id": "a-ben", "agent_type": "crew-backend"}
UMA = {"role": "ui", "name": "crew-ui", "agent_id": "a-uma", "agent_type": "crew-ui"}
TESS = {"role": "tester", "name": "crew-tester", "agent_id": "a-tess", "agent_type": "crew-tester"}


class CrewCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = os.path.realpath(self.tmp.name)
        for d in (".crew", ".git", "api/tests", "ui"):
            os.makedirs(os.path.join(self.project, d))
        with open(os.path.join(self.project, ".git", "HEAD"), "w") as fh:
            fh.write("ref: refs/heads/feature/x\n")
        with open(os.path.join(self.project, ".crew", "roster.json"), "w") as fh:
            json.dump(ROSTER, fh)
        self.roster = crewlib.load_roster(self.project)

    def tearDown(self):
        self.tmp.cleanup()

    def planned(self, approve=True):
        crew.start(self.project, LEAD, "add a health endpoint and show it")
        crew.set_brief(self.project, LEAD, "GET /health returns ok; the UI shows it")
        crew.add_task(self.project, LEAD, self.roster, {"title": "endpoint", "role": "backend", "files": "api/app/**"})
        crew.add_task(self.project, LEAD, self.roster, {"title": "badge", "role": "ui", "files": ["ui/src/Badge.tsx"], "depends_on": "T1"})
        crew.plan(self.project, LEAD, self.roster)
        if approve:
            crew.approve(self.project, LEAD)

    def run_state(self):
        return crewlib.load_run(self.project)

    def touch(self, rel):
        full = os.path.join(self.project, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        open(full, "w").close()


class BoardTests(CrewCase):
    def test_start_opens_gate_closed_and_writes_launcher(self):
        run = crew.start(self.project, LEAD, "do a thing")
        self.assertEqual(run["state"], "intake")
        self.assertEqual(crewlib.current_run_id(self.project), run["id"])
        launcher = os.path.join(self.project, ".crew", "crew")
        self.assertTrue(os.access(launcher, os.X_OK))
        with open(os.path.join(self.project, ".crew", "runs", ".gitignore")) as fh:
            self.assertIn(".tickets/", fh.read())

    def test_second_run_refused_while_one_is_open(self):
        crew.start(self.project, LEAD, "one")
        with self.assertRaises(crew.CrewError):
            crew.start(self.project, LEAD, "two")

    def test_members_cannot_do_lead_steps(self):
        with self.assertRaises(crew.CrewError):
            crew.start(self.project, ANA, "mine")
        self.planned(approve=False)
        with self.assertRaises(crew.CrewError):
            crew.approve(self.project, ANA)
        with self.assertRaises(crew.CrewError):
            crew.close(self.project, ANA)
        self.assertEqual(self.run_state()["state"], "planned")

    def test_plan_needs_brief_and_tasks(self):
        crew.start(self.project, LEAD, "x")
        with self.assertRaisesRegex(crew.CrewError, "no tasks"):
            crew.plan(self.project, LEAD, self.roster)

    def test_task_files_must_be_inside_the_role(self):
        crew.start(self.project, LEAD, "x")
        with self.assertRaisesRegex(crew.CrewError, "outside what the backend role owns"):
            crew.add_task(self.project, LEAD, self.roster, {"title": "t", "role": "backend", "files": "ui/src/App.tsx"})
        with self.assertRaisesRegex(crew.CrewError, "not in the roster"):
            crew.add_task(self.project, LEAD, self.roster, {"title": "t", "role": "data", "files": "x"})
        with self.assertRaisesRegex(crew.CrewError, "tests only"):
            crew.add_task(self.project, LEAD, self.roster, {"title": "t", "role": "tester", "files": "api/app/main.py"})

    def test_plan_file_and_dependency_loop(self):
        crew.start(self.project, LEAD, "x")
        doc = {"brief": "b", "tasks": [{"id": "A", "title": "a", "role": "backend", "files": ["api/a.py"], "depends_on": ["B"]},
                                       {"id": "B", "title": "b", "role": "backend", "files": ["api/b.py"], "depends_on": ["A"]}]}
        with self.assertRaisesRegex(crew.CrewError, "loop"):
            crew.plan(self.project, LEAD, self.roster, doc)
        doc["tasks"][1]["depends_on"] = []
        run = crew.plan(self.project, LEAD, self.roster, doc)
        self.assertEqual(run["state"], "planned")
        self.assertEqual(list(run["tasks"]), ["A", "B"])

    def test_overlapping_parallel_tasks_are_flagged(self):
        crew.start(self.project, LEAD, "x")
        crew.set_brief(self.project, LEAD, "b")
        crew.add_task(self.project, LEAD, self.roster, {"title": "a", "role": "backend", "files": "api/app/**"})
        crew.add_task(self.project, LEAD, self.roster, {"title": "b", "role": "backend", "files": "api/app/main.py"})
        run = crew.plan(self.project, LEAD, self.roster)
        self.assertEqual(len(crew.plan_warnings(run)), 1)

    def test_claim_before_approval_refused(self):
        self.planned(approve=False)
        with self.assertRaisesRegex(crew.CrewError, "not approved"):
            crew.task_claim(self.project, ANA, self.roster, "T1")

    def test_claim_rules(self):
        self.planned()
        with self.assertRaisesRegex(crew.CrewError, "backend task"):
            crew.task_claim(self.project, UMA, self.roster, "T1")
        with self.assertRaisesRegex(crew.CrewError, "waits for T1"):
            crew.task_claim(self.project, UMA, self.roster, "T2")
        with self.assertRaises(crew.CrewError):
            crew.task_claim(self.project, LEAD, self.roster, "T1")
        crew.task_claim(self.project, ANA, self.roster, "T1")
        crew.task_claim(self.project, ANA, self.roster, "T1")  # asking twice is harmless
        with self.assertRaisesRegex(crew.CrewError, "held by crew-backend"):
            crew.task_claim(self.project, BEN, self.roster, "T1")
        run = self.run_state()
        self.assertEqual(len(run["claims"]), 1)
        self.assertEqual(run["claims"][0]["holder"], "a-ana")
        self.assertIn("a-ana", run["members"])

    def test_done_with_failing_check_stays_open(self):
        self.planned()
        crew.task_claim(self.project, ANA, self.roster, "T1")
        with self.assertRaisesRegex(crew.CrewError, "stays open"):
            crew.task_done(self.project, ANA, self.roster, "T1", "added it")
        task = self.run_state()["tasks"]["T1"]
        self.assertEqual(task["state"], "claimed")
        self.assertEqual(task["results"][0]["status"], "fail")
        self.assertEqual(len(self.run_state()["claims"]), 1)

    def test_done_with_passing_check_releases_claim_and_unblocks(self):
        self.planned()
        crew.task_claim(self.project, ANA, self.roster, "T1")
        with self.assertRaises(crew.CrewError):
            crew.task_done(self.project, BEN, self.roster, "T1")  # not the holder
        self.touch("api/ok")
        task = crew.task_done(self.project, ANA, self.roster, "T1", "added it")
        self.assertEqual((task["state"], task["verified"], task["report"]), ("done", "passed", "added it"))
        self.assertEqual(self.run_state()["claims"], [])
        task = crew.task_claim(self.project, UMA, self.roster, "T2")
        done = crew.task_done(self.project, UMA, self.roster, "T2")
        self.assertEqual(done["verified"], "no-checks")  # the ui role has none: recorded, not passed

    def test_timeout_is_unverified_not_passed(self):
        self.roster["roles"]["backend"]["checks"] = ["sleep 5"]
        self.roster["team"] = {"check_timeout": 1}
        self.planned()
        crew.task_claim(self.project, ANA, self.roster, "T1")
        with self.assertRaisesRegex(crew.CrewError, "timed out"):
            crew.task_done(self.project, ANA, self.roster, "T1")
        self.assertEqual(self.run_state()["tasks"]["T1"]["state"], "claimed")

    def test_tester_task_runs_the_checks_of_the_code_it_tests(self):
        task = {"role": "tester", "files": ["api/tests/test_health.py"], "checks": []}
        self.assertEqual(crew.checks_for(task, self.roster), ["test -f api/ok"])

    def test_release_and_extra_claims(self):
        self.planned()
        crew.task_claim(self.project, ANA, self.roster, "T1")
        with self.assertRaisesRegex(crew.CrewError, "held by crew-backend"):
            crew.claim_paths(self.project, BEN, self.roster, ["api/app/main.py"])
        with self.assertRaisesRegex(crew.CrewError, "outside"):
            crew.claim_paths(self.project, BEN, self.roster, ["ui/src/App.tsx"])
        crew.claim_paths(self.project, BEN, self.roster, ["api/db/**"])
        crew.unclaim_paths(self.project, BEN, ["api/db/**"])
        with self.assertRaises(crew.CrewError):
            crew.task_release(self.project, BEN, "T1")
        crew.task_release(self.project, LEAD, "T1")
        run = self.run_state()
        self.assertEqual(run["tasks"]["T1"]["state"], "todo")
        self.assertEqual(run["claims"], [])

    def test_close_keeps_the_record_and_clears_current(self):
        self.planned()
        crew.task_claim(self.project, ANA, self.roster, "T1")
        closed = crew.close(self.project, LEAD)
        self.assertIsNone(crewlib.current_run_id(self.project))
        with open(crewlib.run_file(self.project, closed["id"])) as fh:
            saved = json.load(fh)
        self.assertEqual((saved["state"], saved["claims"]), ("closed", []))
        self.assertIn("T1", crew.board_text(saved))
        crew.start(self.project, LEAD, "next")  # a new run can open now

    def test_board_text(self):
        self.planned(approve=False)
        text = crew.board_text(self.run_state(), self.roster)
        self.assertIn("waiting for the user's approval", text)
        self.assertIn("checks: test -f api/ok", text)


class GuardWithRunTests(CrewCase):
    def decide(self, hook):
        hook.setdefault("cwd", self.project)
        return guard.decide(hook, self.roster, self.project)

    def edit(self, rel, caller=None):
        hook = {"tool_name": "Edit", "tool_input": {"file_path": os.path.join(self.project, rel)}}
        if caller:
            hook.update(agent_type=caller["agent_type"], agent_id=caller["agent_id"])
        return self.decide(hook)

    def bash(self, command, caller=None):
        hook = {"tool_name": "Bash", "tool_input": {"command": command}}
        if caller:
            hook.update(agent_type=caller["agent_type"], agent_id=caller["agent_id"])
        return self.decide(hook)

    def test_plan_gate_blocks_members_until_approval(self):
        self.planned(approve=False)
        self.assertEqual(self.edit("api/app/main.py", ANA)[1], "plan-gate")
        self.assertEqual(self.bash("echo x > api/app/main.py", ANA)[1], "plan-gate")
        self.assertEqual(self.edit("api/tests/test_new.py", TESS)[1], "plan-gate")
        self.assertTrue(self.edit(".crew/notes.md", ANA)[0])   # shared notes stay open
        self.assertTrue(self.edit("api/app/main.py")[0])       # the lead's own session is not a member
        crew.approve(self.project, LEAD)
        self.assertTrue(self.edit("api/app/main.py", ANA)[0])

    def test_no_run_means_no_gate(self):
        self.assertTrue(self.edit("api/app/main.py", ANA)[0])

    def test_claimed_path_denied_to_other_member(self):
        self.planned()
        crew.task_claim(self.project, ANA, self.roster, "T1")
        self.assertTrue(self.edit("api/app/main.py", ANA)[0])
        ok, rule, reason = self.edit("api/app/main.py", BEN)
        self.assertEqual((ok, rule), (False, "claimed"))
        self.assertIn("T1", reason)
        self.assertEqual(self.bash("sed -i '' s/a/b/ api/app/main.py", BEN)[1], "claimed")
        self.touch("api/app/main.py")
        self.assertEqual(self.bash("rm -rf api/app", BEN)[1], "claimed")
        self.assertTrue(self.edit("api/other.py", BEN)[0])     # unclaimed, inside the role
        self.assertEqual(self.edit("ui/x.ts", BEN)[1], "ownership")  # ownership is still the outer wall

    def test_claim_ends_when_task_is_done(self):
        self.planned()
        crew.task_claim(self.project, ANA, self.roster, "T1")
        self.touch("api/ok")
        crew.task_done(self.project, ANA, self.roster, "T1")
        self.assertTrue(self.edit("api/app/main.py", BEN)[0])

    def test_run_state_cannot_be_edited_by_anyone(self):
        self.planned(approve=False)
        run_rel = os.path.join(".crew", "runs", crewlib.current_run_id(self.project), "run.json")
        self.assertEqual(self.edit(run_rel, ANA)[1], "run-state")
        self.assertEqual(self.edit(run_rel)[1], "run-state")
        self.assertEqual(self.bash(f"sed -i '' s/planned/approved/ {run_rel}")[1], "run-state")
        self.assertEqual(self.bash("rm -rf .crew/runs", ANA)[1], "run-state")
        self.assertEqual(self.bash("echo x > .crew/crew", ANA)[1], "run-state")
        self.assertTrue(self.bash(f"cat {run_rel}", ANA)[0])

    def test_lead_only_commands_denied_to_agents(self):
        self.planned(approve=False)
        for command in (".crew/crew approve", "python3 /plugin/scripts/crew.py approve", "cd api && ../.crew/crew close",
                        ".crew/crew task add --title x --role ui --files ui/a", "sh .crew/crew plan"):
            self.assertEqual(self.bash(command, ANA)[1], "lead-only", command)
        self.assertTrue(self.bash(".crew/crew approve")[0])
        self.assertTrue(self.bash(".crew/crew task claim T1", ANA)[0])
        self.assertTrue(self.bash(".crew/crew board", ANA)[0])
        # an agent that is no crew member is still not the lead
        self.assertEqual(self.decide({"tool_name": "Bash", "tool_input": {"command": ".crew/crew approve"},
                                      "agent_type": "general-purpose", "agent_id": "a1"})[1], "lead-only")


class TeammateIdentityTests(CrewCase):
    """An agent-team teammate reports its name as agent_type; its type is in the team config."""

    def setUp(self):
        super().setUp()
        self.config = tempfile.TemporaryDirectory()
        self.old = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = self.config.name
        team = os.path.join(self.config.name, "teams", "session-f41c643e")
        os.makedirs(team)
        # Shape recorded from Claude Code 2.1.332, in-process teammates.
        with open(os.path.join(team, "config.json"), "w") as fh:
            json.dump({"name": "session-f41c643e", "leadSessionId": "f41c643e-5689-42d6-a88f-c3f1d4e0c4b0", "members": [
                {"agentId": "team-lead@session-f41c643e", "name": "team-lead", "agentType": "team-lead", "backendType": "in-process"},
                {"agentId": "api-dev@session-f41c643e", "name": "api-dev", "agentType": "crew-backend", "backendType": "in-process"},
                {"agentId": "ui-dev@session-f41c643e", "name": "ui-dev", "agentType": "crew-ui", "backendType": "in-process"}]}, fh)
        self.team_file = os.path.join(team, "config.json")

    def tearDown(self):
        if self.old is None:
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
        else:
            os.environ["CLAUDE_CONFIG_DIR"] = self.old
        self.config.cleanup()
        super().tearDown()

    def hook(self, rel, name="api-dev", session="f41c643e-5689-42d6-a88f-c3f1d4e0c4b0"):
        return {"tool_name": "Edit", "tool_input": {"file_path": os.path.join(self.project, rel)}, "cwd": self.project,
                "agent_type": name, "agent_id": f"a{name}-6bc375dd0d563545", "session_id": session}

    def test_teammate_gets_its_role_rules(self):
        self.assertEqual(guard.resolve_role(self.hook("x"), self.roster, self.project)[0], "backend")
        self.assertTrue(guard.decide(self.hook("api/app/main.py"), self.roster, self.project)[0])
        self.assertEqual(guard.decide(self.hook("ui/src/App.tsx"), self.roster, self.project)[1], "ownership")
        self.assertEqual(guard.decide(self.hook("api/app/main.py", "ui-dev"), self.roster, self.project)[1], "ownership")

    def test_unknown_name_or_other_session_has_no_role(self):
        self.assertIsNone(guard.resolve_role(self.hook("x", "stranger"), self.roster, self.project)[0])
        self.assertIsNone(guard.resolve_role(self.hook("x", session="00000000-0000"), self.roster, self.project)[0])
        self.assertIsNone(guard.resolve_role(self.hook("x", session=None), self.roster, self.project)[0])

    def test_role_survives_the_member_leaving_the_config(self):
        self.assertEqual(guard.resolve_role(self.hook("x"), self.roster, self.project)[0], "backend")
        os.unlink(self.team_file)
        self.assertEqual(guard.resolve_role(self.hook("x"), self.roster, self.project)[0], "backend")

    def test_broken_config_is_unknown_not_an_error(self):
        with open(self.team_file, "w") as fh:
            fh.write("{not json")
        self.assertIsNone(guard.resolve_role(self.hook("x", "ui-dev"), self.roster, self.project)[0])
        with open(self.team_file, "w") as fh:
            json.dump({"members": "nope"}, fh)
        self.assertIsNone(guard.resolve_role(self.hook("x", "ui-dev"), self.roster, self.project)[0])


class CommandLineTests(CrewCase):
    """crew.py through the shell, with the guard run first as the hook would be."""

    def call(self, args, caller=None, hooked=True, claudecode=True):
        launcher = os.path.join(self.project, ".crew", "crew")
        head = launcher if os.path.exists(launcher) else f"python3 {os.path.join(ROOT, 'scripts', 'crew.py')}"
        command = head + " " + args
        if hooked:
            hook = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.project, "session_id": "s"}
            if caller:
                hook.update(agent_type=caller["agent_type"], agent_id=caller["agent_id"])
            env = dict(os.environ, CLAUDE_PROJECT_DIR=self.project)
            out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "guard.py")], input=json.dumps(hook),
                                 capture_output=True, text=True, env=env)
            if out.stdout.strip():
                return ("denied", json.loads(out.stdout)["hookSpecificOutput"]["permissionDecisionReason"])
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_PROJECT_DIR", "CREW_PROJECT")}
        if claudecode:
            env["CLAUDECODE"] = "1"
        proc = subprocess.run(command, shell=True, cwd=self.project, capture_output=True, text=True, env=env)
        return (proc.returncode, proc.stdout + proc.stderr)

    def test_full_flow_with_identity_from_the_hook(self):
        self.assertEqual(self.call('start "add a health endpoint"')[0], 0)
        self.assertEqual(self.call('brief "GET /health returns ok"')[0], 0)
        self.assertEqual(self.call('task add --title endpoint --role backend --files "api/app/**"')[0], 0)
        code, out = self.call("plan")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.call("approve", ANA)[0], "denied")
        code, out = self.call("task claim T1", ANA)
        self.assertEqual(code, 1)
        self.assertIn("not approved", out)
        self.assertEqual(self.call("approve")[0], 0)
        code, out = self.call("task claim T1", ANA)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.run_state()["tasks"]["T1"]["owner"], "a-ana")
        code, out = self.call("task claim T1", BEN)
        self.assertEqual(code, 1)
        code, out = self.call('task done T1 --report "added it"', ANA)
        self.assertEqual(code, 1)
        self.assertIn("stays open", out)
        self.touch("api/ok")
        code, out = self.call('task done T1 --report "added it"', ANA)
        self.assertEqual(code, 0, out)
        self.assertIn("Checks passed", out)
        code, out = self.call("board", ANA)
        self.assertIn("done, checks passed", out)
        self.assertEqual(self.call("close")[0], 0)
        self.assertEqual(os.listdir(crewlib.tickets_dir(self.project)), [])  # every ticket was collected

    def test_without_the_hook_inside_claude_code_nothing_runs(self):
        self.call('start "x"')
        code, out = self.call("approve", hooked=False)
        self.assertEqual(code, 1)
        self.assertIn("no record of who is calling", out)

    def test_in_a_plain_terminal_the_caller_is_the_lead(self):
        code, out = self.call('start "x"', hooked=False, claudecode=False)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.run_state()["state"], "intake")

    def test_ticket_is_single_use_and_tied_to_the_arguments(self):
        crewlib.write_ticket(self.project, ["task", "claim", "T1"], dict(ANA))
        self.assertIsNone(crewlib.take_ticket(self.project, ["task", "claim", "T2"]))
        self.assertEqual(crewlib.take_ticket(self.project, ["task", "claim", "T1"])["agent_id"], "a-ana")
        self.assertIsNone(crewlib.take_ticket(self.project, ["task", "claim", "T1"]))


if __name__ == "__main__":
    unittest.main()
