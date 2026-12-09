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
        checks.append(("WARN", "roster", "no .crew/roster.json; only the default gates apply (protected main/master, no force push, no merge). Run /skeleton-crew:init"))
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
    if not sources:
        checks.append(("WARN", "deny rules", "no permission rules found in any settings file. The guard is the only layer; add .crew/deny-rules.json to .claude/settings.local.json for a second one"))
    elif missing:
        checks.append(("WARN", "deny rules", f"{len(missing)} recommended deny rules are missing: " + ", ".join(missing[:4]) + (" ..." if len(missing) > 4 else "")))
    else:
        checks.append(("PASS", "deny rules", f"all {len(recommended)} recommended rules present"))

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
        checks.append(("WARN", "allow rules", "these allow rules let the main session run commands the crew blocks: " + ", ".join(conflicts)))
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
