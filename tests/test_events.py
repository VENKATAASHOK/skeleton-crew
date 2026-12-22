import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crew  # noqa: E402
import crewlib  # noqa: E402
import events  # noqa: E402
import guard  # noqa: E402
import scan_repo  # noqa: E402
from test_crew import ANA, BEN, LEAD, UMA, CrewCase  # noqa: E402

SESSION = "f41c643e-5689-42d6-a88f-c3f1d4e0c4b0"
API_DEV = "aapi-dev-6bc375dd0d563545"


class TeamCase(CrewCase):
    """A project plus a team config in the shape recorded from Claude Code 2.1.332."""

    def setUp(self):
        super().setUp()
        self.config = tempfile.TemporaryDirectory()
        self.old = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = self.config.name
        team = os.path.join(self.config.name, "teams", "session-f41c643e")
        os.makedirs(team)
        self.team_file = os.path.join(team, "config.json")
        with open(self.team_file, "w") as fh:
            json.dump({"name": "session-f41c643e", "members": [
                {"agentId": "team-lead@session-f41c643e", "name": "team-lead", "agentType": "team-lead"},
                {"agentId": "api-dev@session-f41c643e", "name": "api-dev", "agentType": "crew-backend"},
                {"agentId": "helper@session-f41c643e", "name": "helper", "agentType": "general-purpose"}]}, fh)

    def tearDown(self):
        if self.old is None:
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
        else:
            os.environ["CLAUDE_CONFIG_DIR"] = self.old
        self.config.cleanup()
        super().tearDown()

    def event(self, name, agent_type="api-dev", agent_id=API_DEV, **more):
        data = {"hook_event_name": name, "session_id": SESSION, "cwd": self.project, "agent_type": agent_type, "agent_id": agent_id}
        if name == "TeammateIdle":
            data.update(teammate_name=agent_type, team_name="session-f41c643e")
        data.update(more)
        return data

    def teammate(self):
        return guard.caller_identity(self.event("x"), self.roster, self.project)


class MemberStopTests(TeamCase):
    def test_teammate_idle_with_a_task_is_sent_back_once_then_released(self):
        self.planned()
        crew.task_claim(self.project, self.teammate(), self.roster, "T1")
        first = events.handle(self.event("TeammateIdle"), self.project)
        self.assertIn("task done T1", first["send_back"])
        self.assertEqual(self.run_state()["tasks"]["T1"]["state"], "claimed")
        self.assertIsNone(events.handle(self.event("TeammateIdle"), self.project))
        run = self.run_state()
        self.assertEqual(run["tasks"]["T1"]["state"], "todo")
        self.assertEqual(run["claims"], [])
        self.assertIn("released", [e["kind"] for e in run["events"]])

    def test_released_files_can_be_edited_by_another_member(self):
        self.planned()
        crew.task_claim(self.project, self.teammate(), self.roster, "T1")
        edit = {"tool_name": "Edit", "tool_input": {"file_path": os.path.join(self.project, "api/app/main.py")}, "cwd": self.project,
                "agent_type": "crew-backend", "agent_id": "a-ben"}
        self.assertEqual(guard.decide(edit, self.roster, self.project)[1], "claimed")
        events.handle(self.event("TeammateIdle"), self.project)
        events.handle(self.event("TeammateIdle"), self.project)
        self.assertTrue(guard.decide(edit, self.roster, self.project)[0])
        crew.task_claim(self.project, BEN, self.roster, "T1")

    def test_teammate_turn_end_is_left_to_teammate_idle(self):
        self.planned()
        crew.task_claim(self.project, self.teammate(), self.roster, "T1")
        self.assertIsNone(events.handle(self.event("SubagentStop", stop_hook_active=False), self.project))
        self.assertEqual(self.run_state()["tasks"]["T1"]["state"], "claimed")
        self.assertNotIn("sent-back", [e["kind"] for e in self.run_state()["events"]])

    def test_subagent_stop_is_sent_back_then_released(self):
        self.planned()
        ana = dict(ANA, agent_id="a423c87fa20f13217")
        crew.task_claim(self.project, ana, self.roster, "T1")
        stop = self.event("SubagentStop", "crew-backend", ana["agent_id"], stop_hook_active=False)
        self.assertIn("T1", events.handle(stop, self.project)["send_back"])
        self.assertIsNone(events.handle(dict(stop, stop_hook_active=True), self.project))
        self.assertEqual(self.run_state()["tasks"]["T1"]["state"], "todo")

    def test_stop_after_done_or_release_goes_ahead(self):
        self.planned()
        self.touch("api/ok")
        crew.task_claim(self.project, self.teammate(), self.roster, "T1")
        crew.task_done(self.project, self.teammate(), self.roster, "T1")
        self.assertIsNone(events.handle(self.event("TeammateIdle"), self.project))
        self.assertEqual(self.run_state()["tasks"]["T1"]["state"], "done")

    def test_extra_claims_are_dropped_when_the_holder_stops(self):
        self.planned()
        crew.claim_paths(self.project, self.teammate(), self.roster, ["api/lib/**"])
        self.assertIsNone(events.handle(self.event("TeammateIdle"), self.project))
        self.assertEqual(self.run_state()["claims"], [])

    def test_other_agents_and_no_run_are_ignored(self):
        self.assertIsNone(events.handle(self.event("TeammateIdle"), self.project))  # no run
        self.planned()
        crew.task_claim(self.project, self.teammate(), self.roster, "T1")
        self.assertIsNone(events.handle(self.event("TeammateIdle", "helper", "ahelper-00000000deadbeef"), self.project))
        self.assertIsNone(events.handle(self.event("SubagentStop", "Explore", "a0123456789abcdef"), self.project))
        self.assertIsNone(events.handle(self.event("TaskCompleted"), self.project))
        self.assertEqual(self.run_state()["tasks"]["T1"]["state"], "claimed")


class MemberStartTests(TeamCase):
    def test_first_sight_gets_the_run_and_its_tasks_once(self):
        self.planned(approve=False)
        first = events.handle(self.event("SubagentStart"), self.project)["context"]
        self.assertIn("not approved", first)
        self.assertIn("T1 endpoint", first)
        self.assertNotIn("badge", first)  # a ui task
        self.assertIsNone(events.handle(self.event("SubagentStart"), self.project))
        self.assertEqual(self.run_state()["members"][API_DEV]["role"], "backend")

    def test_non_members_get_nothing(self):
        self.planned()
        self.assertIsNone(events.handle(self.event("SubagentStart", "Explore", "a0123456789abcdef"), self.project))
        self.assertEqual(self.run_state()["members"], {})


class ScriptTests(TeamCase):
    def run_script(self, data):
        env = dict(os.environ, CLAUDE_PROJECT_DIR=self.project)
        return subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "events.py")], input=json.dumps(data),
                              capture_output=True, text=True, env=env)

    def test_exit_codes_and_output(self):
        self.planned()
        out = self.run_script(self.event("SubagentStart"))
        self.assertEqual(out.returncode, 0)
        self.assertEqual(json.loads(out.stdout)["hookSpecificOutput"]["hookEventName"], "SubagentStart")
        crew.task_claim(self.project, self.teammate(), self.roster, "T1")
        out = self.run_script(self.event("TeammateIdle"))
        self.assertEqual(out.returncode, 2)
        self.assertIn("task done T1", out.stderr)
        out = self.run_script(self.event("TeammateIdle"))
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))
        ana = dict(ANA, agent_id="a423c87fa20f13217")
        crew.task_claim(self.project, ana, self.roster, "T1")
        out = self.run_script(self.event("SubagentStop", "crew-backend", ana["agent_id"], stop_hook_active=False))
        self.assertEqual(out.returncode, 0)
        self.assertEqual(json.loads(out.stdout)["decision"], "block")

    def test_errors_fail_open(self):
        self.planned()
        with open(crewlib.run_file(self.project, self.run_state()["id"]), "w") as fh:
            fh.write("{broken")
        out = self.run_script(self.event("TeammateIdle"))
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "events.py")], input="not json", capture_output=True, text=True)
        self.assertEqual(out.returncode, 0)


class UnidentifiedTeammateTests(TeamCase):
    def edit(self, rel, name="ghost"):
        return {"tool_name": "Edit", "tool_input": {"file_path": os.path.join(self.project, rel)}, "cwd": self.project,
                "agent_type": name, "agent_id": f"a{name}-6bc375dd0d563545", "session_id": SESSION}

    def test_outside_a_run_it_has_no_role_rules(self):
        self.assertTrue(guard.decide(self.edit("ui/x.ts"), self.roster, self.project)[0])

    def test_during_a_run_it_cannot_write(self):
        self.planned()
        self.assertEqual(guard.decide(self.edit("ui/x.ts"), self.roster, self.project)[1], "unidentified")
        bash = dict(self.edit("x"), tool_name="Bash", tool_input={"command": "echo hi > api/app/x.py"})
        self.assertEqual(guard.decide(bash, self.roster, self.project)[1], "unidentified")
        read = dict(self.edit("x"), tool_name="Bash", tool_input={"command": "ls api"})
        self.assertTrue(guard.decide(read, self.roster, self.project)[0])
        crew.close(self.project, LEAD)
        self.assertTrue(guard.decide(self.edit("ui/x.ts"), self.roster, self.project)[0])

    def test_a_listed_non_crew_teammate_and_plain_subagents_are_not_affected(self):
        self.planned()
        self.assertTrue(guard.decide(self.edit("ui/x.ts", "helper"), self.roster, self.project)[0])
        sub = dict(self.edit("ui/x.ts"), agent_type="general-purpose", agent_id="a0123456789abcdef")
        self.assertTrue(guard.decide(sub, self.roster, self.project)[0])

    def test_a_teammate_seen_before_keeps_its_role_when_the_config_goes(self):
        self.planned()
        self.assertTrue(guard.decide(self.edit("api/app/x.py", "api-dev"), self.roster, self.project)[0])
        os.unlink(self.team_file)
        self.assertEqual(guard.decide(self.edit("ui/x.ts", "api-dev"), self.roster, self.project)[1], "ownership")


class TeamSettingsTests(CrewCase):
    def test_member_limit(self):
        self.roster["team"] = {"max_members": 1}
        crew.start(self.project, LEAD, "two things")
        crew.set_brief(self.project, LEAD, "b")
        crew.add_task(self.project, LEAD, self.roster, {"title": "a", "role": "backend", "files": "api/a/**"})
        crew.add_task(self.project, LEAD, self.roster, {"title": "b", "role": "ui", "files": "ui/b/**"})
        crew.plan(self.project, LEAD, self.roster)
        crew.approve(self.project, LEAD)
        crew.task_claim(self.project, ANA, self.roster, "T1")
        with self.assertRaisesRegex(crew.CrewError, "max_members"):
            crew.task_claim(self.project, UMA, self.roster, "T2")
        crew.task_release(self.project, ANA, "T1")
        crew.task_claim(self.project, UMA, self.roster, "T2")

    def test_mode(self):
        old = os.environ.pop("CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS", None)
        try:
            self.assertEqual(crew.pick_mode({}), "delegate")
            self.assertEqual(crew.pick_mode({"team": {"mode": "team"}}), "team")
            self.assertEqual(crew.pick_mode({"team": {"mode": "team"}}, "delegate"), "delegate")
            os.environ["CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS"] = "1"
            self.assertEqual(crew.pick_mode({"team": {"mode": "auto"}}), "team")
            self.assertEqual(crew.pick_mode({"team": {"mode": "delegate"}}), "delegate")
        finally:
            os.environ.pop("CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS", None)
            if old is not None:
                os.environ["CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS"] = old

    def test_roster_validation(self):
        ok = dict(self.roster, team={"mode": "auto", "max_members": 4, "check_timeout": 300})
        self.assertEqual(crewlib.validate_roster(ok), [])
        self.assertTrue(crewlib.validate_roster(dict(self.roster, team={"mode": "swarm"})))
        self.assertTrue(crewlib.validate_roster(dict(self.roster, team={"max_members": 0})))
        self.assertTrue(crewlib.validate_roster(dict(self.roster, team={"check_timeout": True})))
        bad = json.loads(json.dumps(self.roster))
        bad["roles"]["backend"]["model"] = "sonnet\ntools: Bash"
        self.assertTrue(crewlib.validate_roster(bad))
        bad["roles"]["backend"]["model"] = "sonnet"
        self.assertEqual(crewlib.validate_roster(bad), [])

    def test_scan_proposes_a_team_and_writes_the_model(self):
        fixture = os.path.join(ROOT, "tests", "fixtures", "web-api")
        repo_map = scan_repo.scan(fixture)
        roster = scan_repo.roster_from_map(repo_map)
        self.assertEqual(roster["team"]["mode"], "auto")
        self.assertEqual(crewlib.validate_roster(roster), [])
        name, role = next((n, r) for n, r in roster["roles"].items() if n not in ("tester", "reviewer"))
        plain = scan_repo.render_agent("builder", name, role, roster, repo_map)
        self.assertNotIn("model:", plain.split("---")[1])
        self.assertNotIn("{{", plain)
        with_model = scan_repo.render_agent("builder", name, dict(role, model="sonnet"), roster, repo_map)
        self.assertIn("\nmodel: sonnet\n", with_model.split("---")[1])
        self.assertIn("\nmodel: opus\n", scan_repo.set_model(with_model, "opus").split("---")[1])
        self.assertEqual(scan_repo.set_model(with_model, "opus").count("model:"), 1)
        self.assertEqual(scan_repo.set_model(plain, None), plain)


if __name__ == "__main__":
    unittest.main()
