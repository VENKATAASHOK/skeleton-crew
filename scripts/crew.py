#!/usr/bin/env python3
"""The crew's board: one run, its plan, who holds which files, and what is verified done.

This script is the only writer of run state (.crew/runs/<id>/run.json). The lead and the
crew members call it through the shell; the guard hook reads the same state to hold the
plan gate and the file claims, and denies edits to the state files themselves.

  crew.py start "<request>" [--mode team|delegate]   open a run (lead)
  crew.py brief "<text>"             record the agreed brief (lead)
  crew.py task add --title .. --role .. --files a,b [--depends-on T1] [--done-when ..] (lead)
  crew.py plan [--file plan.json]    load tasks from a file, check the plan, mark it planned (lead)
  crew.py approve                    open the gate, after the user said yes (lead)
  crew.py task claim T1              take a task and claim its files (member of the task's role)
  crew.py task done T1 [--report ..] run the role's checks; done only if they pass
  crew.py task done T9 --verdict approve|changes --report ..   record a review (reviewer)
  crew.py task release T1            give a task back (its holder, or the lead)
  crew.py claim <path>...            claim more paths inside your role's ownership
  crew.py unclaim <path>...          drop paths you claimed
  crew.py post "<text>"              leave a note on the board
  crew.py board [--json]             show the run
  crew.py report [--run <id>]        write the run's HTML report (also written by close)
  crew.py close                      end the run (lead)

Who is calling comes from a ticket the guard leaves for each crew command it lets through
(see crewlib). Typed in a terminal outside Claude Code, the caller is the lead.

Python 3.9+, standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crewlib  # noqa: E402

OPEN_STATES = ("intake", "planned", "approved")
NO_FILE_ROLES = ("reviewer",)
VERDICTS = ("approve", "changes")
OUTPUT_KEPT = 4000
DEFAULT_CHECK_TIMEOUT = 300
HUMAN = {"role": "lead", "name": "lead", "agent_id": None, "agent_type": None}


class CrewError(Exception):
    """A refusal with a message for whoever ran the command."""


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def find_project(start: Optional[str] = None) -> str:
    env = os.environ.get("CREW_PROJECT") or os.environ.get("CLAUDE_PROJECT_DIR")
    if env and os.path.isfile(os.path.join(env, crewlib.ROSTER_REL)):
        return os.path.abspath(env)
    d = os.path.abspath(start or os.getcwd())
    while True:
        if os.path.isfile(os.path.join(d, crewlib.ROSTER_REL)):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            raise CrewError("No .crew/roster.json found here or above. Run /skeleton-crew:init in the repository first.")
        d = parent


# --------------------------------------------------------------------- state

class Board:
    """Load the open run under the lock, let the caller change it, save on success."""

    def __init__(self, project: str, need_open: bool = True) -> None:
        self.project = project
        self.need_open = need_open
        self.run: Dict[str, Any] = {}
        self._lock = crewlib.run_lock(project)

    def __enter__(self) -> Dict[str, Any]:
        self._lock.__enter__()
        try:
            run = crewlib.load_run(self.project)
            if run is None or run.get("state") not in OPEN_STATES:
                if self.need_open:
                    raise CrewError("No run is open. The lead starts one with: crew start \"<request>\"")
                run = {}
            self.run = run
            return run
        except BaseException:
            self._lock.__exit__(None, None, None)
            raise

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        try:
            if exc_type is None and self.run.get("id"):
                crewlib.write_json(crewlib.run_file(self.project, self.run["id"]), self.run)
        finally:
            self._lock.__exit__(None, None, None)


def note(run: Dict[str, Any], kind: str, caller: Dict[str, Any], text: str, task: Optional[str] = None) -> None:
    entry = {"at": now(), "kind": kind, "who": caller.get("name") or "?", "text": text}
    if task:
        entry["task"] = task
    run.setdefault("events", []).append(entry)


def remember(run: Dict[str, Any], caller: Dict[str, Any]) -> None:
    agent_id = caller.get("agent_id")
    if agent_id and agent_id not in run.setdefault("members", {}):
        run["members"][agent_id] = {"name": caller.get("name"), "role": caller.get("role"), "first_seen": now()}


def require_lead(caller: Dict[str, Any], what: str) -> None:
    if caller.get("role") != "lead":
        raise CrewError(f"Only the lead may {what}.")


def require_member(caller: Dict[str, Any], roster: Dict[str, Any]) -> Dict[str, Any]:
    role = caller.get("role")
    if role == "lead" or role not in roster.get("roles", {}) or not caller.get("agent_id"):
        raise CrewError("This command is for a crew member (a crew-* agent). The lead hands tasks out; it does not hold them.")
    return roster["roles"][role]


def get_task(run: Dict[str, Any], task_id: str) -> Dict[str, Any]:
    task = run.get("tasks", {}).get(task_id)
    if not task:
        raise CrewError(f"There is no task {task_id}. Tasks: {', '.join(run.get('tasks', {})) or 'none yet'}.")
    return task


def split_list(value: Optional[str]) -> List[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


def within(patterns: List[str], path: str) -> bool:
    """Whether a path or glob lies inside a set of ownership globs."""
    literal = re.split(r"[*?\[]", path, maxsplit=1)[0]
    if literal == path:
        return crewlib.any_match(patterns, path)
    return crewlib.any_match(patterns, literal + "x") or crewlib.any_match(patterns, literal.rstrip("/") + "/x")


# ---------------------------------------------------------------- lead steps

def pick_mode(roster: Dict[str, Any], asked: Optional[str] = None) -> str:
    """'team' runs the members as agent-team teammates, 'delegate' as subagents. 'auto'
    picks team when agent teams are switched on for this session."""
    mode = asked or (roster.get("team") or {}).get("mode") or "auto"
    if mode != "auto":
        return mode
    on = os.environ.get("CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS", "").strip().lower() in ("1", "true", "yes", "on")
    return "team" if on else "delegate"


def start(project: str, caller: Dict[str, Any], request: str, mode: str = "delegate") -> Dict[str, Any]:
    require_lead(caller, "start a run")
    if not request.strip():
        raise CrewError("Say what the run is for: crew start \"<request>\"")
    with crewlib.run_lock(project):
        existing = crewlib.load_run(project)
        if existing and existing.get("state") in OPEN_STATES:
            raise CrewError(f"Run {existing['id']} is still open ({existing['state']}). Close it first with: crew close")
        run_id = time.strftime("%Y%m%d-%H%M%S")
        while os.path.exists(os.path.join(crewlib.runs_dir(project), run_id)):
            run_id += "x"
        run = {"version": 1, "id": run_id, "created": now(), "state": "intake", "mode": mode,
               "request": request.strip(), "brief": "", "tasks": {}, "claims": [], "members": {}, "events": []}
        note(run, "start", caller, request.strip())
        os.makedirs(os.path.join(crewlib.runs_dir(project), run_id))
        crewlib.write_json(crewlib.run_file(project, run_id), run)
        with open(os.path.join(crewlib.runs_dir(project), "current"), "w", encoding="utf-8") as fh:
            fh.write(run_id + "\n")
        write_support_files(project)
    return run


def write_support_files(project: str) -> None:
    """The launcher members call, and ignore rules for files that are local to this machine."""
    launcher = os.path.join(project, crewlib.LAUNCHER_REL)
    script = os.path.abspath(__file__)
    with open(launcher, "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\n# Written by Skeleton Crew for this machine. Members run: .crew/crew <command>\n"
                 f"CREW_PROJECT=\"$(cd \"$(dirname \"$0\")/..\" && pwd)\" exec python3 '{script}' \"$@\"\n")
    os.chmod(launcher, 0o755)
    for path, lines in ((os.path.join(project, ".crew", ".gitignore"), ["crew", "guard.log"]),
                        (os.path.join(crewlib.runs_dir(project), ".gitignore"), [".tickets/", ".lock", ".members.json", "current"])):
        have: List[str] = []
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as fh:
                have = fh.read().splitlines()
        missing = [line for line in lines if line not in have]
        if missing:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write("\n".join(missing) + "\n")


def set_brief(project: str, caller: Dict[str, Any], text: str) -> None:
    require_lead(caller, "write the brief")
    with Board(project) as run:
        run["brief"] = text.strip()
        note(run, "brief", caller, text.strip())


def add_task(project: str, caller: Dict[str, Any], roster: Dict[str, Any], spec: Dict[str, Any]) -> str:
    require_lead(caller, "add tasks")
    with Board(project) as run:
        task_id = _add_task(run, roster, spec)
        note(run, "task-added", caller, run["tasks"][task_id]["title"], task_id)
        if run["state"] == "approved" and run["tasks"][task_id]["role"] != "reviewer":
            # Work added after approval is reviewed too: an open review waits for it.
            for other in run["tasks"].values():
                if other["role"] == "reviewer" and other["state"] != "done" and task_id not in other["depends_on"]:
                    other["depends_on"].append(task_id)
        return task_id


def _add_task(run: Dict[str, Any], roster: Dict[str, Any], spec: Dict[str, Any]) -> str:
    title = str(spec.get("title") or "").strip()
    role = str(spec.get("role") or "").strip()
    if not title:
        raise CrewError("A task needs a title.")
    roles = roster.get("roles", {})
    if role not in roles:
        raise CrewError(f"Task '{title}': role '{role}' is not in the roster. Roles: {', '.join(roles) or 'none'}.")
    files = spec.get("files") or []
    if isinstance(files, str):
        files = split_list(files)
    owns = roles[role].get("owns", [])
    if role not in NO_FILE_ROLES:
        if not files:
            raise CrewError(f"Task '{title}': list the files or folders it will change (--files). They become the member's claim.")
        if role == "tester":
            tests = roster.get("test_paths", [])
            outside = [f for f in files if tests and not within(tests, f)]
            if outside:
                raise CrewError(f"Task '{title}': the tester edits tests only, and {', '.join(outside)} is not under test_paths.")
        else:
            outside = [f for f in files if owns and not within(owns, f)]
            if outside:
                raise CrewError(f"Task '{title}': {', '.join(outside)} is outside what the {role} role owns ({', '.join(owns)}). Give that part to the role that owns it.")
    depends = spec.get("depends_on") or []
    if isinstance(depends, str):
        depends = split_list(depends)
    task_id = str(spec.get("id") or "").strip() or f"T{len(run['tasks']) + 1}"
    if task_id in run["tasks"]:
        raise CrewError(f"Task id {task_id} is already used.")
    if not re.match(r"^[A-Za-z0-9_-]{1,20}$", task_id):
        raise CrewError(f"Task id '{task_id}' must be letters, digits, - or _.")
    checks = spec.get("checks") or []
    if isinstance(checks, str):
        checks = [checks]
    run["tasks"][task_id] = {"id": task_id, "title": title, "role": role, "files": list(files), "depends_on": list(depends),
                             "done_when": str(spec.get("done_when") or "").strip(), "checks": list(checks),
                             "state": "todo", "owner": None, "owner_name": None, "results": [], "report": ""}
    return task_id


def plan(project: str, caller: Dict[str, Any], roster: Dict[str, Any], document: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Check the plan as a whole and mark the run planned. With a document, load its tasks first."""
    require_lead(caller, "plan the run")
    with Board(project) as run:
        if run["state"] == "approved":
            raise CrewError("The plan is already approved. Add follow-up tasks with: crew task add")
        if document:
            if document.get("brief"):
                run["brief"] = str(document["brief"]).strip()
            run["tasks"] = {}
            for spec in document.get("tasks") or []:
                if not isinstance(spec, dict):
                    raise CrewError("Each task in the plan file must be an object.")
                _add_task(run, roster, spec)
        problems = plan_problems(run)
        if problems:
            raise CrewError("The plan is not ready:\n- " + "\n- ".join(problems))
        run["state"] = "planned"
        note(run, "planned", caller, f"{len(run['tasks'])} tasks")
        return run


def plan_problems(run: Dict[str, Any]) -> List[str]:
    tasks = run.get("tasks", {})
    problems: List[str] = []
    if not tasks:
        problems.append("there are no tasks")
    if not run.get("brief"):
        problems.append("there is no brief (crew brief \"<what we agreed to build>\")")
    for task in tasks.values():
        for dep in task["depends_on"]:
            if dep not in tasks:
                problems.append(f"{task['id']} depends on {dep}, which does not exist")
    # A cycle would leave tasks nobody can ever claim.
    state: Dict[str, int] = {}

    def visit(task_id: str) -> bool:
        if state.get(task_id) == 1:
            return True
        if state.get(task_id) == 2 or task_id not in tasks:
            return False
        state[task_id] = 1
        looped = any(visit(d) for d in tasks[task_id]["depends_on"])
        state[task_id] = 2
        return looped

    if any(visit(t) for t in tasks):
        problems.append("the depends-on links form a loop")
    return problems


def plan_warnings(run: Dict[str, Any]) -> List[str]:
    """Tasks that claim the same files and may run at the same time: only one can hold them."""
    tasks = list(run.get("tasks", {}).values())

    def reaches(a: Dict[str, Any], b: str, seen: Optional[set] = None) -> bool:
        seen = seen or set()
        for dep in a["depends_on"]:
            if dep == b or (dep not in seen and dep in run["tasks"] and reaches(run["tasks"][dep], b, seen | {dep})):
                return True
        return False

    out = []
    for i, a in enumerate(tasks):
        for b in tasks[i + 1:]:
            hit = crewlib.paths_conflict(a["files"], b["files"])
            if hit and not reaches(a, b["id"]) and not reaches(b, a["id"]):
                out.append(f"{a['id']} and {b['id']} both list {hit} and neither waits for the other; whoever claims second will be refused until the first is done")
    return out


def approve(project: str, caller: Dict[str, Any]) -> Dict[str, Any]:
    require_lead(caller, "approve the plan")
    with Board(project) as run:
        if run["state"] == "approved":
            return run
        if run["state"] != "planned":
            raise CrewError("There is no checked plan to approve yet. Run: crew plan")
        run["state"] = "approved"
        run["approved_at"] = now()
        note(run, "approved", caller, "plan approved; members may claim tasks and edit")
        return run


def close(project: str, caller: Dict[str, Any]) -> Dict[str, Any]:
    require_lead(caller, "close the run")
    with Board(project) as run:
        run["state"] = "closed"
        run["closed_at"] = now()
        run["claims"] = []
        open_tasks = [t["id"] for t in run["tasks"].values() if t["state"] != "done"]
        note(run, "closed", caller, ("all tasks done" if not open_tasks else "closed with open tasks: " + ", ".join(open_tasks)) + "; " + review_status(run))
        crewlib.write_json(crewlib.run_file(project, run["id"]), run)
        try:
            os.unlink(os.path.join(crewlib.runs_dir(project), "current"))
        except OSError:
            pass
        closed = dict(run)
        run.clear()  # nothing left for Board to save
        return closed


# -------------------------------------------------------------- member steps

def task_claim(project: str, caller: Dict[str, Any], roster: Dict[str, Any], task_id: str) -> Dict[str, Any]:
    require_member(caller, roster)
    with Board(project) as run:
        task = get_task(run, task_id)
        if run["state"] != "approved":
            raise CrewError("The plan is not approved yet, so tasks cannot be claimed. Wait for the lead.")
        if task["role"] != caller["role"]:
            raise CrewError(f"{task_id} is a {task['role']} task and you are {caller['role']}.")
        if task["state"] == "done":
            raise CrewError(f"{task_id} is already done.")
        if task["state"] == "claimed":
            if task["owner"] == caller["agent_id"]:
                return task
            raise CrewError(f"{task_id} is held by {task['owner_name']}. If that member is gone, the lead can free it with: crew task release {task_id}")
        waiting = [d for d in task["depends_on"] if run["tasks"][d]["state"] != "done"]
        if waiting:
            raise CrewError(f"{task_id} waits for {', '.join(waiting)}, which {'is' if len(waiting) == 1 else 'are'} not done yet.")
        for claim in run["claims"]:
            if claim["holder"] != caller["agent_id"]:
                hit = crewlib.paths_conflict(task["files"], claim["paths"])
                if hit:
                    raise CrewError(f"{task_id} needs {hit}, which {claim['holder_name']} holds"
                                    + (f" for {claim['task']}" if claim.get("task") else "") + ". Wait until that is done.")
        limit = (roster.get("team") or {}).get("max_members")
        busy = {t["owner"] for t in run["tasks"].values() if t["state"] == "claimed"} - {caller["agent_id"]}
        if limit and len(busy) >= int(limit):
            raise CrewError(f"{len(busy)} members are already working and the roster allows {limit} at a time (team.max_members). Wait until one finishes.")
        task.update(state="claimed", owner=caller["agent_id"], owner_name=caller["name"], claimed_at=now())
        if task["files"]:
            run["claims"].append({"holder": caller["agent_id"], "holder_name": caller["name"], "role": caller["role"],
                                  "task": task_id, "paths": list(task["files"]), "at": now()})
        remember(run, caller)
        note(run, "claimed", caller, ", ".join(task["files"]) or "no files", task_id)
        return task


def checks_for(task: Dict[str, Any], roster: Dict[str, Any]) -> List[str]:
    """The task's own checks, else its role's, else (for the tester) the checks of every
    builder role whose paths the task touches."""
    if task.get("checks"):
        return list(task["checks"])
    roles = roster.get("roles", {})
    own = roles.get(task["role"], {}).get("checks") or []
    if own or task["role"] != "tester":
        return list(own)
    found: List[str] = []
    for name, role in roles.items():
        if name in ("tester", "reviewer") or not role.get("owns"):
            continue
        if any(within(role["owns"], f) for f in task["files"]):
            found += [c for c in role.get("checks") or [] if c not in found]
    return found


def run_checks(project: str, commands: List[str], timeout: int) -> List[Dict[str, Any]]:
    results = []
    for command in commands:
        began = time.time()
        try:
            proc = subprocess.run(command, shell=True, cwd=project, capture_output=True, timeout=timeout)
            output = (proc.stdout + proc.stderr).decode("utf-8", "replace")
            status, code = ("pass" if proc.returncode == 0 else "fail"), proc.returncode
        except subprocess.TimeoutExpired as exc:
            output = ((exc.stdout or b"") + (exc.stderr or b"")).decode("utf-8", "replace")
            status, code = "timeout", None
        results.append({"command": command, "status": status, "exit": code, "seconds": round(time.time() - began, 1),
                        "output": output[-OUTPUT_KEPT:], "at": now()})
        if status != "pass":
            break  # the first failure is enough to keep the task open
    return results


def task_done(project: str, caller: Dict[str, Any], roster: Dict[str, Any], task_id: str, report: str = "",
              verdict: Optional[str] = None) -> Dict[str, Any]:
    """Run the checks and mark the task done only if every one passes. The checks run
    outside the lock: they can be slow, and other members keep working meanwhile.
    A review task also needs a verdict; 'changes' records the round and reopens the task."""
    with Board(project) as run:
        task = get_task(run, task_id)
        if task["state"] == "done":
            return task
        if task["state"] != "claimed":
            raise CrewError(f"{task_id} has not been claimed. Claim it first: crew task claim {task_id}")
        if caller.get("role") != "lead" and task["owner"] != caller.get("agent_id"):
            raise CrewError(f"{task_id} is held by {task['owner_name']}; only its holder or the lead can mark it done.")
        if task["role"] == "reviewer":
            if caller.get("role") != "reviewer":
                raise CrewError(f"{task_id} is a review. Only the reviewer records its verdict.")
            if verdict not in VERDICTS:
                raise CrewError(f"{task_id} is a review, so it needs a verdict: crew task done {task_id} --verdict approve|changes --report \"<findings>\"")
            if not report.strip():
                raise CrewError("A review needs its findings: add --report \"<what you checked and what you found>\"")
            rounds = run.setdefault("reviews", [])
            rounds.append({"round": len(rounds) + 1, "task": task_id, "by": caller["name"], "verdict": verdict, "report": report.strip(), "at": now()})
            if verdict == "changes":
                task.update(state="todo", owner=None, owner_name=None, report=report.strip())
                run["claims"] = [c for c in run["claims"] if c.get("task") != task_id]
                note(run, "review", caller, "changes requested; the review reopens after the follow-up tasks", task_id)
                return json.loads(json.dumps(dict(task, verdict="changes")))
            note(run, "review", caller, "approved", task_id)
        elif verdict:
            raise CrewError("--verdict is for review tasks only.")
        commands = checks_for(task, roster)
    timeout = int((roster.get("team") or {}).get("check_timeout", DEFAULT_CHECK_TIMEOUT))
    results = run_checks(project, commands, timeout)
    failed = next((r for r in results if r["status"] != "pass"), None)
    with Board(project) as run:
        task = get_task(run, task_id)
        task["results"] = results
        if report.strip():
            task["report"] = report.strip()
        if failed:
            task["attempts"] = task.get("attempts", 0) + 1
            word = "timed out, so it is unverified" if failed["status"] == "timeout" else f"failed (exit {failed['exit']})"
            note(run, "check-failed", caller, f"{failed['command']} {word}", task_id)
        else:
            task.update(state="done", done_at=now(), verified="passed" if results else "no-checks")
            if task["role"] == "reviewer":
                task["verdict"] = "approve"
            run["claims"] = [c for c in run["claims"] if c.get("task") != task_id]
            note(run, "done", caller, f"{len(results)} checks passed" if results else "no checks are defined for this task; done is unverified", task_id)
        done = json.loads(json.dumps(task))
    if failed:
        word = f"timed out after {timeout}s" if failed["status"] == "timeout" else f"failed with exit {failed['exit']}"
        raise CrewError(f"{task_id} stays open: `{failed['command']}` {word}.\n--- output (end) ---\n{failed['output'].rstrip()}\n---\n"
                        f"Fix it and run the command again: crew task done {task_id}")
    return done


def task_release(project: str, caller: Dict[str, Any], task_id: str) -> None:
    with Board(project) as run:
        task = get_task(run, task_id)
        if task["state"] != "claimed":
            raise CrewError(f"{task_id} is not held by anyone.")
        if caller.get("role") != "lead" and task["owner"] != caller.get("agent_id"):
            raise CrewError(f"{task_id} is held by {task['owner_name']}; only its holder or the lead can release it.")
        note(run, "released", caller, f"was held by {task['owner_name']}", task_id)
        task.update(state="todo", owner=None, owner_name=None)
        run["claims"] = [c for c in run["claims"] if c.get("task") != task_id]


def claim_paths(project: str, caller: Dict[str, Any], roster: Dict[str, Any], paths: List[str]) -> None:
    role = require_member(caller, roster)
    if caller["role"] in NO_FILE_ROLES:
        raise CrewError("The reviewer does not change files, so it has nothing to claim.")
    with Board(project) as run:
        if run["state"] != "approved":
            raise CrewError("The plan is not approved yet, so nothing can be claimed.")
        allowed = roster.get("test_paths", []) if caller["role"] == "tester" else role.get("owns", [])
        outside = [p for p in paths if allowed and not within(allowed, p)]
        if outside:
            raise CrewError(f"{', '.join(outside)} is outside what the {caller['role']} role may edit ({', '.join(allowed)}).")
        for claim in run["claims"]:
            if claim["holder"] != caller["agent_id"]:
                hit = crewlib.paths_conflict(paths, claim["paths"])
                if hit:
                    raise CrewError(f"{hit} is held by {claim['holder_name']}" + (f" for {claim['task']}" if claim.get("task") else "") + ".")
        run["claims"].append({"holder": caller["agent_id"], "holder_name": caller["name"], "role": caller["role"],
                              "task": None, "paths": list(paths), "at": now()})
        remember(run, caller)
        note(run, "claimed", caller, ", ".join(paths))


def unclaim_paths(project: str, caller: Dict[str, Any], paths: List[str]) -> None:
    with Board(project) as run:
        kept = []
        for claim in run["claims"]:
            mine = claim["holder"] == caller.get("agent_id") or caller.get("role") == "lead"
            if mine and not claim.get("task"):
                claim["paths"] = [p for p in claim["paths"] if p not in paths]
                if not claim["paths"]:
                    continue
            kept.append(claim)
        run["claims"] = kept
        note(run, "unclaimed", caller, ", ".join(paths))


def post(project: str, caller: Dict[str, Any], text: str, task: Optional[str] = None) -> None:
    if not text.strip():
        raise CrewError("Nothing to post.")
    with Board(project) as run:
        if task:
            get_task(run, task)
        remember(run, caller)
        note(run, "post", caller, text.strip(), task)


# ---------------------------------------------------- events from the hooks

def member_started(project: str, caller: Dict[str, Any]) -> Optional[str]:
    """First sight of a crew member in an open run: record it and return what it should
    know about the run. Returns None on later sights, and when no run is open."""
    agent_id = caller.get("agent_id")
    if not agent_id or caller.get("role") in (None, "lead"):
        return None
    with Board(project, need_open=False) as run:
        if not run or agent_id in run.get("members", {}):
            return None
        remember(run, caller)
        note(run, "joined", caller, f"{caller['role']} member")
        mine = [t for t in run["tasks"].values() if t["role"] == caller["role"] and t["state"] != "done"]
        lines = [f"A Skeleton Crew run is open ({run['id']}, state: {run['state']}). You are {caller['name']}, role {caller['role']}. The board is `.crew/crew <command>`."]
        if run["state"] != "approved":
            lines.append("The plan is not approved yet, so the hook denies every change to project files. Read and plan only until the lead says the plan is approved.")
        else:
            lines.append("Claim a task before you edit (`.crew/crew task claim <id>`); finish it with `.crew/crew task done <id> --report \"<what changed>\"`, which runs the checks and keeps the task open if one fails.")
        if run.get("brief"):
            lines.append(f"Brief: {run['brief']}")
        for task in mine:
            state = "free" if task["state"] == "todo" else f"held by {task['owner_name']}"
            after = f", after {', '.join(task['depends_on'])}" if task["depends_on"] else ""
            lines.append(f"- {task['id']} {task['title']} ({state}{after}); files: {', '.join(task['files']) or 'none'}")
        return "\n".join(lines)


def member_stopped(project: str, caller: Dict[str, Any], can_send_back: bool = True) -> Optional[str]:
    """A member is stopping (a subagent ends, a teammate goes idle). If it still holds a
    task, send it back once with what to do; the second time, free the task and its files
    so the run is not stuck behind a member that is gone. Returns the message to send
    back, or None to let it stop."""
    agent_id = caller.get("agent_id")
    if not agent_id:
        return None
    with Board(project, need_open=False) as run:
        if not run:
            return None
        held = [t for t in run["tasks"].values() if t["state"] == "claimed" and t["owner"] == agent_id]
        member = run.setdefault("members", {}).get(agent_id)
        if member is None:
            if not held and not any(c["holder"] == agent_id for c in run["claims"]):
                return None
            remember(run, caller)
            member = run["members"][agent_id]
        sent = member.setdefault("sent_back", [])
        again = [t for t in held if t["id"] not in sent]
        if again and can_send_back:
            for task in again:
                sent.append(task["id"])
                note(run, "sent-back", caller, "stopped while holding the task; told to finish or release it", task["id"])
            ids = ", ".join(t["id"] for t in again)
            first = again[0]["id"]
            return (f"You still hold {ids} on the crew board, so your work is not recorded as done. Do one of these now:\n"
                    f"- finished: run `.crew/crew task done {first} --report \"<what you changed>\"`. It runs the checks; if one fails, fix it and run it again.\n"
                    f"- cannot finish, or waiting for an answer: run `.crew/crew post \"<what is missing>\" --task {first}` and then `.crew/crew task release {first}`.\n"
                    f"If you stop again without doing either, the task and its files are freed for another member.")
        for task in held:
            note(run, "released", caller, f"{caller['name']} stopped without finishing; the task and its files are free again", task["id"])
            task.update(state="todo", owner=None, owner_name=None)
        before = len(run["claims"])
        run["claims"] = [c for c in run["claims"] if c["holder"] != agent_id]
        if not held and before != len(run["claims"]):
            note(run, "unclaimed", caller, "stopped; its extra claims are released")
        return None


# --------------------------------------------------------------------- views

def review_status(run: Dict[str, Any]) -> str:
    """One line on where the review stands, for the board and the report."""
    reviews = [t for t in run.get("tasks", {}).values() if t["role"] == "reviewer"]
    rounds = run.get("reviews", [])
    if not reviews:
        return "not reviewed: the plan has no review task"
    if all(t["state"] == "done" for t in reviews):
        return f"review approved by {rounds[-1]['by']}" + (f" after {len(rounds)} rounds" if len(rounds) > 1 else "") if rounds else "review approved"
    if rounds and rounds[-1]["verdict"] == "changes":
        return f"review asked for changes (round {len(rounds)}); not approved yet"
    return "not reviewed yet"


def board_text(run: Dict[str, Any], roster: Optional[Dict[str, Any]] = None) -> str:
    lines = [f"Run {run['id']}  state: {run['state']}  mode: {run.get('mode', 'delegate')}",
             f"Request: {run['request']}"]
    if run.get("brief"):
        lines.append(f"Brief: {run['brief']}")
    gate = {"intake": "closed: no plan yet, members cannot edit", "planned": "closed: waiting for the user's approval, members cannot edit",
            "approved": "open", "closed": "run closed"}[run["state"]]
    lines.append(f"Plan gate: {gate}")
    lines.append("")
    lines.append("Tasks")
    if not run["tasks"]:
        lines.append("  none yet")
    for task in run["tasks"].values():
        status = task["state"]
        if status == "claimed":
            status = f"claimed by {task['owner_name']}"
            if task.get("attempts"):
                status += f", checks failed x{task['attempts']}"
        elif status == "done" and task["role"] == "reviewer":
            status = "done, approved"
        elif status == "done":
            status = "done, checks passed" if task.get("verified") == "passed" else "done, unverified (no checks)"
        lines.append(f"  {task['id']}  [{task['role']}]  {task['title']}  -- {status}")
        if task["files"]:
            lines.append(f"      files: {', '.join(task['files'])}")
        if task["depends_on"]:
            lines.append(f"      after: {', '.join(task['depends_on'])}")
        if task["done_when"]:
            lines.append(f"      done when: {task['done_when']}")
        checks = checks_for(task, roster) if roster else task.get("checks", [])
        if checks:
            lines.append(f"      checks: {'; '.join(checks)}")
    lines.append("")
    lines.append(f"Review: {review_status(run)}")
    if run.get("claims"):
        lines.append("")
        lines.append("Claims")
        for claim in run["claims"]:
            lines.append(f"  {claim['holder_name']} ({claim['role']}){' ' + claim['task'] if claim.get('task') else ''}: {', '.join(claim['paths'])}")
    recent = run.get("events", [])[-8:]
    if recent:
        lines.append("")
        lines.append("Recent")
        for event in recent:
            task = f" {event['task']}" if event.get("task") else ""
            lines.append(f"  {event['at'][11:]} {event['who']} {event['kind']}{task}: {event['text'][:160]}")
    return "\n".join(lines)


def latest_run(project: str) -> Optional[Dict[str, Any]]:
    run = crewlib.load_run(project)
    if run:
        return run
    try:
        ids = sorted(d for d in os.listdir(crewlib.runs_dir(project)) if os.path.isfile(crewlib.run_file(project, d)))
    except OSError:
        return None
    if not ids:
        return None
    with open(crewlib.run_file(project, ids[-1]), "r", encoding="utf-8") as fh:
        return json.load(fh)


# ----------------------------------------------------------------------- CLI

def resolve_caller(project: str, args: List[str]) -> Dict[str, Any]:
    ticket = crewlib.take_ticket(project, args)
    if ticket:
        return ticket
    if os.environ.get("CLAUDECODE"):
        raise CrewError("The Skeleton Crew hook left no record of who is calling, so this command was not run. "
                        "Run it as its own plain command (.crew/crew <command> ...), without variables or command substitution in its arguments, "
                        "and check the plugin's hook is enabled.")
    return dict(HUMAN)  # typed in a terminal, outside Claude Code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="crew", description="The crew's board: plan, claims and verified done.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("start"); p.add_argument("request"); p.add_argument("--mode", choices=crewlib.TEAM_MODES)
    p = sub.add_parser("brief"); p.add_argument("text")
    p = sub.add_parser("plan"); p.add_argument("--file")
    sub.add_parser("approve")
    sub.add_parser("close")
    p = sub.add_parser("claim"); p.add_argument("paths", nargs="+")
    p = sub.add_parser("unclaim"); p.add_argument("paths", nargs="+")
    p = sub.add_parser("post"); p.add_argument("text"); p.add_argument("--task")
    p = sub.add_parser("board"); p.add_argument("--json", action="store_true")
    task = sub.add_parser("task").add_subparsers(dest="action", required=True)
    p = task.add_parser("add")
    p.add_argument("--title", required=True); p.add_argument("--role", required=True); p.add_argument("--files", default="")
    p.add_argument("--depends-on", default=""); p.add_argument("--done-when", default=""); p.add_argument("--check", action="append", default=[])
    p.add_argument("--id", default="")
    p = task.add_parser("claim"); p.add_argument("task_id")
    p = task.add_parser("done"); p.add_argument("task_id"); p.add_argument("--report", default=""); p.add_argument("--verdict", choices=VERDICTS)
    p = sub.add_parser("report"); p.add_argument("--run", default="")
    p = task.add_parser("release"); p.add_argument("task_id")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(argv)
    try:
        project = find_project()
        roster = crewlib.load_roster(project)
        if args.command == "board":
            run = latest_run(project)
            if not run:
                print("No run yet. The lead starts one with: crew start \"<request>\"")
            else:
                print(json.dumps(run, indent=1) if args.json else board_text(run, roster))
            return 0
        if args.command == "report":
            import report
            print(f"Report written: {report.write(project, args.run or None)}")
            return 0
        caller = resolve_caller(project, argv)
        if args.command == "start":
            run = start(project, caller, args.request, pick_mode(roster, args.mode))
            how = "agent-team teammates" if run["mode"] == "team" else "subagents"
            print(f"Run {run['id']} is open. Mode: {run['mode']} (members run as {how}).\n"
                  f"The plan gate is closed: crew members cannot change files until the plan is approved.\n"
                  f"Members call the board as: .crew/crew <command>")
        elif args.command == "brief":
            set_brief(project, caller, args.text)
            print("Brief recorded.")
        elif args.command == "plan":
            document = None
            if args.file:
                with open(args.file, "r", encoding="utf-8") as fh:
                    document = json.load(fh)
            run = plan(project, caller, roster, document)
            print(board_text(run, roster))
            for warning in plan_warnings(run):
                print(f"\nNote: {warning}.")
            print("\nThe plan is checked. Show it to the user. After they say yes, run: crew approve")
        elif args.command == "approve":
            approve(project, caller)
            print("Plan approved. The gate is open: members may claim their tasks and edit the files they claim.")
        elif args.command == "close":
            run = close(project, caller)
            left = [t["id"] for t in run["tasks"].values() if t["state"] != "done"]
            print(f"Run {run['id']} closed." + (f" Not done: {', '.join(left)}." if left else " Every task is done.") + f" {review_status(run).capitalize()}.")
            try:
                import report
                print(f"Report written: {report.write(project, run['id'])}")
            except Exception as exc:  # the run is closed either way
                print(f"The report could not be written ({exc!r}). Try: crew report --run {run['id']}")
        elif args.command == "claim":
            claim_paths(project, caller, roster, args.paths)
            print(f"Claimed: {', '.join(args.paths)}")
        elif args.command == "unclaim":
            unclaim_paths(project, caller, args.paths)
            print(f"Released: {', '.join(args.paths)}")
        elif args.command == "post":
            post(project, caller, args.text, args.task)
            print("Posted.")
        elif args.action == "add":
            task_id = add_task(project, caller, roster, {"id": args.id, "title": args.title, "role": args.role, "files": args.files,
                                                           "depends_on": args.depends_on, "done_when": args.done_when, "checks": args.check})
            print(f"Added {task_id}.")
        elif args.action == "claim":
            task = task_claim(project, caller, roster, args.task_id)
            print(f"{task['id']} is yours: {task['title']}\nFiles claimed for you: {', '.join(task['files']) or 'none'}"
                  + (f"\nDone when: {task['done_when']}" if task["done_when"] else "")
                  + f"\nWhen finished, run: .crew/crew task done {task['id']} --report \"<what you changed>\"")
        elif args.action == "done":
            task = task_done(project, caller, roster, args.task_id, args.report, args.verdict)
            ran = "; ".join(f"{r['command']} ({r['seconds']}s)" for r in task["results"])
            if task.get("verdict") == "changes" and task["state"] != "done":
                print(f"Recorded: changes requested. {task['id']} is open again and waits for the follow-up tasks the lead adds. Tell the lead what needs fixing, by role.")
            elif task["role"] == "reviewer":
                print(f"{task['id']} is done: review approved.")
            else:
                print(f"{task['id']} is done. " + (f"Checks passed: {ran}" if ran else "No checks are defined for it, so it is recorded as unverified."))
        elif args.action == "release":
            task_release(project, caller, args.task_id)
            print(f"{args.task_id} is free again.")
        return 0
    except CrewError as exc:
        print(f"crew: {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(f"crew: could not read or write the run state: {exc!r}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
