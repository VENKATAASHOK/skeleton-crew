"""Shared helpers for Skeleton Crew scripts. Python 3.9+, standard library only."""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
import time
from typing import Any, Dict, List, Optional

ROSTER_REL = os.path.join(".crew", "roster.json")
MAP_REL = os.path.join(".crew", "repo-map.json")
LOG_REL = os.path.join(".crew", "guard.log")

# Defaults that apply when a project has no roster. They are deliberately small:
# only the rules that any agent should be subject to in any repository.
DEFAULT_ROSTER: Dict[str, Any] = {
    "version": 1,
    "protected_branches": ["main", "master"],
    "pr_base": None,
    "agents_may_commit": True,
    "agents_may_push": True,
    "builders_may_edit_tests": False,
    "blocked_commands": [],
    "deny_read": [],
    "test_paths": [],
    "roles": {},
    "cross_review": [],
}

# Files only a human may change. Agents editing these could widen their own powers.
HUMAN_ONLY_FILES = [
    ".crew/roster.json",
    ".claude/settings.json",
    ".claude/settings.local.json",
]


def project_dir(hook_input: Optional[Dict[str, Any]] = None) -> str:
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        return os.path.abspath(env)
    if hook_input and hook_input.get("cwd"):
        return os.path.abspath(hook_input["cwd"])
    return os.getcwd()


def load_roster(project: str) -> Dict[str, Any]:
    """Return the project's roster merged over the defaults. Missing file means defaults."""
    roster = json.loads(json.dumps(DEFAULT_ROSTER))
    path = os.path.join(project, ROSTER_REL)
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError("roster.json must be a JSON object")
        roster.update(data)
        roster["_path"] = path
    return roster


def validate_roster(roster: Dict[str, Any]) -> List[str]:
    """Return a list of problems. Empty list means valid."""
    problems: List[str] = []
    for key in ("protected_branches", "blocked_commands", "deny_read", "test_paths", "cross_review"):
        if not isinstance(roster.get(key, []), list):
            problems.append(f"{key} must be a list")
    for key in ("agents_may_commit", "agents_may_push", "builders_may_edit_tests"):
        if not isinstance(roster.get(key, True), bool):
            problems.append(f"{key} must be true or false")
    for pat in roster.get("blocked_commands", []):
        try:
            re.compile(pat)
        except re.error as exc:
            problems.append(f"blocked_commands pattern {pat!r} is not a valid regex: {exc}")
    roles = roster.get("roles", {})
    if not isinstance(roles, dict):
        problems.append("roles must be an object keyed by role name")
        return problems
    seen_agents: Dict[str, str] = {}
    for name, role in roles.items():
        if not isinstance(role, dict):
            problems.append(f"role {name} must be an object")
            continue
        agent = role.get("agent")
        if not agent:
            problems.append(f"role {name} has no agent name")
        elif agent in seen_agents:
            problems.append(f"agent {agent} is used by both {seen_agents[agent]} and {name}")
        else:
            seen_agents[agent] = name
        if name not in ("tester", "reviewer") and not role.get("owns"):
            problems.append(f"builder role {name} owns no paths")
    # Ownership overlap: two builder roles that could both match one path.
    builders = [(n, r.get("owns", [])) for n, r in roles.items() if n not in ("tester", "reviewer")]
    for i, (n1, o1) in enumerate(builders):
        for n2, o2 in builders[i + 1:]:
            for p1 in o1:
                for p2 in o2:
                    if patterns_overlap(p1, p2):
                        problems.append(f"roles {n1} and {n2} overlap: {p1!r} and {p2!r}")
    for key, value in roster.items():
        if isinstance(value, str) and looks_like_secret(value):
            problems.append(f"{key} looks like a credential; the roster must never hold secrets")
    return problems


def looks_like_secret(value: str) -> bool:
    return bool(re.search(r"(?i)(ghp_[a-z0-9]{20,}|pul-[0-9a-f]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY)", value))


def patterns_overlap(a: str, b: str) -> bool:
    """Conservative overlap test for directory-style globs such as 'api/**' and 'api/db/**'."""
    pa = a.rstrip("/").replace("/**", "")
    pb = b.rstrip("/").replace("/**", "")
    if "*" in pa or "*" in pb:
        return pa == pb
    return pa == pb or pa.startswith(pb + "/") or pb.startswith(pa + "/")


_glob_cache: Dict[str, "re.Pattern[str]"] = {}


def glob_to_regex(pattern: str) -> "re.Pattern[str]":
    """Translate a gitignore-style glob to a regex over a forward-slash relative path.

    '**' matches across directories, '*' within one segment. A pattern without a
    slash matches the file name in any directory.
    """
    cached = _glob_cache.get(pattern)
    if cached:
        return cached
    pat = pattern.strip()
    anchored = "/" in pat.rstrip("/")
    if pat.endswith("/"):
        pat = pat + "**"
    out = []
    i = 0
    while i < len(pat):
        ch = pat[i]
        if pat.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pat.startswith("**", i):
            out.append(".*")
            i += 2
        elif ch == "*":
            out.append("[^/]*")
            i += 1
        elif ch == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(ch))
            i += 1
    body = "".join(out)
    regex = re.compile("^" + body + "$") if anchored else re.compile("(^|.*/)" + body + "$")
    _glob_cache[pattern] = regex
    return regex


def glob_match(pattern: str, relpath: str) -> bool:
    relpath = relpath.replace(os.sep, "/")
    while relpath.startswith("./"):
        relpath = relpath[2:]
    return bool(glob_to_regex(pattern).match(relpath))


def any_match(patterns: List[str], relpath: str) -> bool:
    return any(glob_match(p, relpath) for p in patterns)


def relative_to_project(path: str, project: str) -> Optional[str]:
    """Project-relative path with forward slashes, or None if outside the project."""
    if not path:
        return None
    absolute = os.path.abspath(os.path.join(project, os.path.expanduser(path)))
    proj = os.path.abspath(project)
    try:
        rel = os.path.relpath(absolute, proj)
    except ValueError:
        return None
    if rel.startswith(".."):
        return None
    return rel.replace(os.sep, "/")


def current_branch(project: str) -> Optional[str]:
    """Read the current branch from .git without spawning git. Handles worktrees."""
    git_path = os.path.join(project, ".git")
    try:
        if os.path.isfile(git_path):
            with open(git_path, "r", encoding="utf-8") as fh:
                line = fh.read().strip()
            if line.startswith("gitdir:"):
                git_path = os.path.join(project, line[len("gitdir:"):].strip())
        head = os.path.join(git_path, "HEAD")
        with open(head, "r", encoding="utf-8") as fh:
            ref = fh.read().strip()
    except OSError:
        return None
    if ref.startswith("ref: refs/heads/"):
        return ref[len("ref: refs/heads/"):]
    return None


def branch_is_protected(branch: Optional[str], roster: Dict[str, Any]) -> bool:
    if not branch:
        return False
    return any(glob_match(p, branch) for p in roster.get("protected_branches", []))


def split_shell(command: str) -> List[List[str]]:
    """Split a shell command into simple commands (by ;, &&, ||, |) and tokenize each."""
    parts = re.split(r"\s*(?:&&|\|\||;|\|)\s*", command)
    result: List[List[str]] = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        try:
            tokens = shlex.split(part)
        except ValueError:
            tokens = part.split()
        if tokens:
            result.append(tokens)
    return result


def path_like_tokens(command: str) -> List[str]:
    """Tokens in a command that look like file paths, with redirect targets included."""
    found: List[str] = []
    for tokens in split_shell(command):
        for tok in tokens:
            t = tok.lstrip("<>")
            if not t or t.startswith("-"):
                continue
            if "/" in t or t.startswith(".") or "." in os.path.basename(t):
                found.append(t)
    return found


def log_line(project: str, message: str) -> None:
    """Append one line to the guard log. Never raises."""
    try:
        target = None
        crew_dir = os.path.join(project, ".crew")
        if os.path.isdir(crew_dir):
            target = os.path.join(project, LOG_REL)
        elif os.environ.get("CLAUDE_PLUGIN_DATA"):
            os.makedirs(os.environ["CLAUDE_PLUGIN_DATA"], exist_ok=True)
            target = os.path.join(os.environ["CLAUDE_PLUGIN_DATA"], "guard.log")
        if not target:
            return
        with open(target, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%dT%H:%M:%S") + " " + message + "\n")
    except Exception:
        return


def read_json_stdin() -> Dict[str, Any]:
    raw = sys.stdin.read()
    if not raw.strip():
        return {}
    return json.loads(raw)
