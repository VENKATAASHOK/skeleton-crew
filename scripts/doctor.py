#!/usr/bin/env python3
"""Check a Skeleton Crew setup and report what is missing. Standard library only."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crewlib  # noqa: E402

Check = Tuple[str, str, str]  # (status, name, detail)


def read_settings(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def permission_rules(project: str) -> Tuple[List[str], List[str], List[str]]:
    deny: List[str] = []
    allow: List[str] = []
    sources: List[str] = []
    home = os.path.expanduser("~")
    for path in (os.path.join(home, ".claude", "settings.json"),
                 os.path.join(project, ".claude", "settings.json"),
                 os.path.join(project, ".claude", "settings.local.json")):
        data = read_settings(path)
        perms = data.get("permissions", {}) if isinstance(data, dict) else {}
        if perms:
            sources.append(path)
        deny.extend(perms.get("deny", []) or [])
        allow.extend(perms.get("allow", []) or [])
    return deny, allow, sources


def unowned_paths(project: str, roster: Dict[str, Any]) -> List[str]:
    """Top-level entries holding tracked files that no builder role owns and that are not tests."""
    owns = [p for n, r in roster.get("roles", {}).items() if n not in ("tester", "reviewer") for p in (r.get("owns") or [])]
    if not owns:
        return []
    try:
        out = subprocess.run(["git", "-C", project, "ls-files", "-z"], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return []
    if out.returncode != 0:
        return []
    tests = roster.get("test_paths", [])
    found: List[str] = []
    for rel in out.stdout.decode("utf-8", "replace").split("\0"):
        if not rel or rel.startswith((".crew/", ".claude/", ".github/")) or "/" not in rel:
            continue  # root files (README, licence, lockfiles) are the lead's unless a role claims them
        if crewlib.any_match(owns, rel) or crewlib.any_match(tests, rel):
            continue
        top = rel.split("/")[0] + "/"
        if top not in found:
            found.append(top)
    return found


def run(project: str) -> List[Check]:
    checks: List[Check] = []
    v = sys.version_info
    checks.append(("PASS" if v >= (3, 9) else "FAIL", "python", f"{v.major}.{v.minor}.{v.micro} (need 3.9+)"))
    try:
        out = subprocess.run(["git", "--version"], capture_output=True, timeout=5)
        checks.append(("PASS", "git", out.stdout.decode().strip()))
    except (OSError, subprocess.SubprocessError):
        checks.append(("FAIL", "git", "git not found on PATH"))

    roster_path = os.path.join(project, crewlib.ROSTER_REL)
    if not os.path.isfile(roster_path):
        checks.append(("WARN", "roster", "no .crew/roster.json; only the default gates apply (protected main/master, no force push, no merge, no rm -rf of / or home). Run /skeleton-crew:init"))
        roster = crewlib.load_roster(project)
    else:
        try:
            roster = crewlib.load_roster(project)
            problems = crewlib.validate_roster(roster)
            if problems:
                checks.append(("FAIL", "roster", "; ".join(problems)))
            else:
                checks.append(("PASS", "roster", f"{len(roster.get('roles', {}))} roles, {len(roster.get('protected_branches', []))} protected branches, {len(roster.get('blocked_commands', []))} blocked command patterns"))
        except Exception as exc:
            checks.append(("FAIL", "roster", f"cannot load: {exc!r}. The guard denies every tool call until this is fixed"))
            roster = crewlib.DEFAULT_ROSTER
        for name, role in roster.get("roles", {}).items():
            agent_file = os.path.join(project, ".claude", "agents", f"{role.get('agent', 'crew-' + name)}.md")
            checks.append(("PASS" if os.path.isfile(agent_file) else "WARN", f"agent {name}",
                           os.path.relpath(agent_file, project) + ("" if os.path.isfile(agent_file) else " is missing; re-run init with --apply")))
        unowned = unowned_paths(project, roster)
        if unowned:
            checks.append(("WARN", "ownership", f"{len(unowned)} top-level paths have files no builder role owns, so no crew builder may edit them: "
                           + ", ".join(unowned[:6]) + (" ..." if len(unowned) > 6 else "") + ". Add them to a role's owns, or re-run init"))
        elif any(n not in ("tester", "reviewer") for n in roster.get("roles", {})):
            checks.append(("PASS", "ownership", "every tracked file is owned by a builder role or is a test"))
        if roster.get("trace"):
            checks.append(("WARN", "trace", "\"trace\": true is set in the roster: every tool call is logged to .crew/guard.log. Remove it when you have finished checking"))

    branch = crewlib.current_branch(project)
    if branch and crewlib.branch_is_protected(branch, roster):
        checks.append(("WARN", "branch", f"you are on protected branch '{branch}'. Agents cannot push from here; create a feature branch"))
    else:
        checks.append(("PASS", "branch", branch or "detached or not a git repo"))

    deny, allow, sources = permission_rules(project)
    recommended = ["Bash(git push --force *)", "Bash(git push -f *)"]
    deny_file = os.path.join(project, ".crew", "deny-rules.json")
    if os.path.isfile(deny_file):
        recommended = read_settings(deny_file).get("permissions", {}).get("deny", recommended)
    missing = [r for r in recommended if r not in deny]
    how = "Add them with: scan_repo.py --merge-settings project (shared) or local (this machine)"
    if not sources:
        checks.append(("WARN", "deny rules", "no permission rules found in any settings file, so only the hook is enforcing the policy. " + how))
    elif missing:
        checks.append(("WARN", "deny rules", f"{len(missing)} of {len(recommended)} deny rules are not in any settings file: " + ", ".join(missing[:4]) + (" ..." if len(missing) > 4 else "") + ". " + how))
    else:
        checks.append(("PASS", "deny rules", f"all {len(recommended)} recommended rules present"))

    if roster.get("deny_read"):
        sandbox_on = False
        home = os.path.expanduser("~")
        for path in (os.path.join(home, ".claude", "settings.json"), os.path.join(project, ".claude", "settings.json"),
                     os.path.join(project, ".claude", "settings.local.json")):
            box = read_settings(path).get("sandbox")
            if isinstance(box, dict) and "enabled" in box:
                sandbox_on = bool(box["enabled"])  # later files override earlier ones
        read_rules = sum(1 for r in deny if r.startswith("Read("))
        if sandbox_on and read_rules:
            checks.append(("PASS", "sandbox", f"on; Claude Code applies the {read_rules} Read deny rules to every shell command at the OS level"))
        elif sandbox_on:
            checks.append(("WARN", "sandbox", "on, but no Read deny rules are in a settings file, so the sandbox does not hide the deny_read paths. " + how))
        else:
            checks.append(("WARN", "sandbox", "off. The hook stops commands that name a deny_read path, but a recursive tool such as grep -r or tar can still read one it was not pointed at. "
                           "Turn the sandbox on with /sandbox: Claude Code then applies the Read deny rules to every shell command"))

    conflicts = []
    for rule in allow:
        m = re.match(r"Bash\((.+)\)", rule)
        if not m:
            continue
        body = m.group(1).rstrip(" *")
        for pat in roster.get("blocked_commands", []):
            if re.search(pat, body):
                conflicts.append(rule)
                break
        if re.search(r"git push.*(-f|--force)", body) or body.startswith(("pulumi up", "terraform apply", "kubectl apply", "docker push")):
            if rule not in conflicts:
                conflicts.append(rule)
    if conflicts:
        checks.append(("WARN", "allow rules", "these allow rules pre-approve commands the policy blocks (the hook still denies them, but remove the rules): " + ", ".join(conflicts)))
    else:
        checks.append(("PASS", "allow rules", "no allow rule conflicts with the blocked commands"))

    secrets = []
    for rel in ("bitbucket-pipelines.yml", ".github/workflows", ".gitlab-ci.yml"):
        p = os.path.join(project, rel)
        paths = [p] if os.path.isfile(p) else ([os.path.join(p, f) for f in os.listdir(p)] if os.path.isdir(p) else [])
        for path in paths:
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    text = fh.read(200_000)
            except OSError:
                continue
            if crewlib.looks_like_secret(text):
                secrets.append(os.path.relpath(path, project))
    if secrets:
        checks.append(("FAIL", "secrets in CI config", "a value that looks like a credential is committed in: " + ", ".join(secrets) + ". Rotate it and move it to a CI secret"))
    return checks


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", default=os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    checks = run(os.path.abspath(args.project))
    if args.json:
        print(json.dumps([{"status": s, "check": n, "detail": d} for s, n, d in checks], indent=2))
    else:
        for status, name, detail in checks:
            print(f"{status:4} {name}: {detail}")
        fails = sum(1 for s, _, _ in checks if s == "FAIL")
        warns = sum(1 for s, _, _ in checks if s == "WARN")
        print(f"\n{fails} fail, {warns} warn")
    return 0


if __name__ == "__main__":
    sys.exit(main())
