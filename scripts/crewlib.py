"""Shared helpers for Skeleton Crew scripts. Python 3.9+, standard library only."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from typing import Any, Dict, Iterator, List, Optional

try:
    import fcntl
except ImportError:  # Windows: no advisory locks; writes stay atomic but are not serialised
    fcntl = None  # type: ignore

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import shellparse  # noqa: E402

ROSTER_REL = os.path.join(".crew", "roster.json")
MAP_REL = os.path.join(".crew", "repo-map.json")
LOG_REL = os.path.join(".crew", "guard.log")
RUNS_REL = os.path.join(".crew", "runs")
LAUNCHER_REL = ".crew/crew"
TICKET_SECONDS = 900  # a permission prompt can sit between the hook and the command
TEAM_MODES = ("auto", "team", "delegate")

# Recursive delete of the filesystem root or the home directory. Blocked with or without a roster.
RM_ROOT_OR_HOME = r"^rm\s+(-\S+\s+)*(-[a-zA-Z]*[rR][a-zA-Z]*|--recursive)\s+(\S+\s+)*(/|~|\$HOME|\$\{HOME\})/?\*?(\s|$)"

# Files that look like secrets by name but are safe to read: committed examples and templates.
SAFE_SUFFIXES = (".example", ".sample", ".template", ".dist")

# Defaults that apply when a project has no roster. They are deliberately small:
# only the rules that any agent should be subject to in any repository.
DEFAULT_ROSTER: Dict[str, Any] = {
    "version": 1,
    "protected_branches": ["main", "master"],
    "pr_base": None,
    "agents_may_commit": True,
    "agents_may_push": True,
    "builders_may_edit_tests": False,
    "blocked_commands": [RM_ROOT_OR_HOME],
    "blocked_scripts": [],
    "deny_read": [],
    "test_paths": [],
    "roles": {},
    "cross_review": [],
}

# Files only the lead may change. A subagent editing these could widen its own powers.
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
    for key in ("protected_branches", "blocked_commands", "blocked_scripts", "deny_read", "test_paths", "cross_review"):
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
        if "model" in role and not (isinstance(role["model"], str) and re.match(r"^[A-Za-z0-9._\[\]-]+$", role["model"])):
            problems.append(f"role {name}: model must be a model name such as sonnet, opus, haiku or inherit")
    team = roster.get("team", {})
    if not isinstance(team, dict):
        problems.append("team must be an object")
    else:
        if team.get("mode", "auto") not in TEAM_MODES:
            problems.append("team.mode must be one of: " + ", ".join(TEAM_MODES))
        for key in ("max_members", "check_timeout"):
            value = team.get(key, 1)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                problems.append(f"team.{key} must be a whole number of 1 or more")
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


def relative_to_project(path: str, project: str, cwd: Optional[str] = None) -> Optional[str]:
    """Project-relative path with forward slashes, or None if outside the project.

    A relative path is resolved against cwd when given, otherwise against the project.
    Symbolic links are followed, so a link to a denied file is the denied file."""
    if not path:
        return None
    absolute = os.path.realpath(os.path.join(cwd or project, os.path.expanduser(path)))
    proj = os.path.realpath(project)
    try:
        rel = os.path.relpath(absolute, proj)
    except ValueError:
        return None
    if rel == ".." or rel.startswith(".." + os.sep):
        return None
    return rel.replace(os.sep, "/")


def git_dir(start: str) -> Optional[str]:
    """The .git directory for the repository that contains start. Handles worktrees."""
    d = os.path.abspath(start)
    for _ in range(40):
        git_path = os.path.join(d, ".git")
        if os.path.isdir(git_path):
            return git_path
        if os.path.isfile(git_path):
            try:
                with open(git_path, "r", encoding="utf-8") as fh:
                    line = fh.read().strip()
            except OSError:
                return None
            if line.startswith("gitdir:"):
                return os.path.normpath(os.path.join(d, line[len("gitdir:"):].strip()))
            return None
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent
    return None


def current_branch(start: str) -> Optional[str]:
    """Read the current branch from .git without spawning git. Works from a subdirectory."""
    gd = git_dir(start)
    if not gd:
        return None
    try:
        with open(os.path.join(gd, "HEAD"), "r", encoding="utf-8") as fh:
            ref = fh.read().strip()
    except OSError:
        return None
    if ref.startswith("ref: refs/heads/"):
        return ref[len("ref: refs/heads/"):]
    return None


_branch_cache: Dict[str, "re.Pattern[str]"] = {}


def branch_match(pattern: str, branch: str) -> bool:
    """Match a whole branch name. '*' stays inside one path segment, '**' crosses them.
    Unlike file globs, 'main' does not match 'feature/main'."""
    regex = _branch_cache.get(pattern)
    if regex is None:
        out = []
        i = 0
        while i < len(pattern):
            if pattern.startswith("**", i):
                out.append(".*")
                i += 2
            elif pattern[i] == "*":
                out.append("[^/]*")
                i += 1
            elif pattern[i] == "?":
                out.append("[^/]")
                i += 1
            else:
                out.append(re.escape(pattern[i]))
                i += 1
        regex = re.compile("^" + "".join(out) + "$")
        _branch_cache[pattern] = regex
    return bool(regex.match(branch))


def branch_is_protected(branch: Optional[str], roster: Dict[str, Any]) -> bool:
    if not branch:
        return False
    return any(branch_match(p, branch) for p in roster.get("protected_branches", []))


def established_test(project: str, rel: str, roster: Dict[str, Any]) -> bool:
    """Whether a test file is one the builder must not change: it exists on the base
    branch, or (when there is no base to compare with) it is tracked by git. A test
    the builder added on this branch is theirs to keep editing."""
    if not os.path.exists(os.path.join(project, rel)):
        return False
    base = roster.get("pr_base")
    refs = ([f"origin/{base}", base] if base else []) + ["origin/HEAD"]
    try:
        for ref in refs:
            probe = subprocess.run(["git", "-C", project, "rev-parse", "--verify", "--quiet", ref + "^{commit}"],
                                   capture_output=True, timeout=5)
            if probe.returncode != 0:
                continue
            base_commit = subprocess.run(["git", "-C", project, "merge-base", "HEAD", ref], capture_output=True, timeout=5)
            commit = base_commit.stdout.decode().strip() if base_commit.returncode == 0 else ref
            out = subprocess.run(["git", "-C", project, "cat-file", "-e", f"{commit}:{rel}"], capture_output=True, timeout=5)
            return out.returncode == 0
        out = subprocess.run(["git", "-C", project, "ls-files", "--error-unmatch", "--", rel], capture_output=True, timeout=5)
        if out.returncode == 0:
            return True
        inside = subprocess.run(["git", "-C", project, "rev-parse", "--is-inside-work-tree"], capture_output=True, timeout=5)
        return inside.returncode != 0  # not a git repository: every existing test counts
    except (OSError, subprocess.SubprocessError):
        return True


def split_shell(command: str, cwd: str = "") -> List[List[str]]:
    """Every simple command a command line would run, tokenized. See shellparse for the limits."""
    return [c.argv for c in shellparse.commands(command, cwd) if c.argv]


def path_like_tokens(command: str, cwd: str = "") -> List[str]:
    """Tokens in a command that look like file paths, with redirect targets included."""
    found: List[str] = []
    for cmd in shellparse.commands(command, cwd):
        for tok in list(cmd.argv) + [t for _, t in cmd.redirects]:
            if not tok or tok.startswith("-"):
                continue
            if "/" in tok or tok.startswith(".") or "." in os.path.basename(tok):
                found.append(tok)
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


# ------------------------------------------------------------- team identity

def claude_config_dir() -> str:
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def team_agent_type(session_id: Optional[str], name: Optional[str]) -> Optional[str]:
    """The agent type an agent-team teammate was spawned with, looked up by teammate name.

    Hooks receive the teammate's name as agent_type, so the type has to come from the team
    config Claude Code keeps for the session. That file is not a documented interface: any
    surprise in it means 'unknown', never an error."""
    member = team_member(session_id, name)
    found = member.get("agentType") if member else None
    return found if isinstance(found, str) and found else None


def team_member(session_id: Optional[str], name: Optional[str]) -> Optional[Dict[str, Any]]:
    """A teammate's entry in the session's team config, or None when the config cannot be
    read or does not list that name."""
    if not session_id or not name:
        return None
    path = os.path.join(claude_config_dir(), "teams", "session-" + str(session_id)[:8], "config.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            config = json.load(fh)
        for member in config.get("members", []):
            if isinstance(member, dict) and member.get("name") == name:
                return member
    except (OSError, ValueError, AttributeError):
        return None
    return None


def is_teammate_id(agent_id: Optional[str], agent_type: Optional[str]) -> bool:
    """Teammate ids are 'a<name>-<16 hex>' and hooks pass the name as agent_type; a
    subagent's id is 'a<hex>'. Observed on Claude Code 2.1.332, not documented."""
    if not agent_id or not agent_type:
        return False
    return bool(re.match(r"^a" + re.escape(agent_type) + r"-[0-9a-f]{8,}$", agent_id))


# ------------------------------------------------------------------ run state

def runs_dir(project: str) -> str:
    return os.path.join(project, RUNS_REL)


@contextlib.contextmanager
def run_lock(project: str) -> Iterator[None]:
    """Serialise writers of run state. Advisory, so only crew.py and the guard take part."""
    os.makedirs(runs_dir(project), exist_ok=True)
    fh = open(os.path.join(runs_dir(project), ".lock"), "a+")
    try:
        if fcntl:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        try:
            if fcntl:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        finally:
            fh.close()


def write_json(path: str, data: Any) -> None:
    """Write through a temporary file so a reader never sees half a document."""
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
        fh.write("\n")
    os.replace(tmp, path)


def current_run_id(project: str) -> Optional[str]:
    try:
        with open(os.path.join(runs_dir(project), "current"), "r", encoding="utf-8") as fh:
            run_id = fh.read().strip()
    except OSError:
        return None
    return run_id if re.match(r"^[A-Za-z0-9._-]+$", run_id) else None


def run_file(project: str, run_id: str) -> str:
    return os.path.join(runs_dir(project), run_id, "run.json")


def load_run(project: str) -> Optional[Dict[str, Any]]:
    """The open run, or None when there is none. Raises if the run file is unreadable."""
    run_id = current_run_id(project)
    if not run_id:
        return None
    path = run_file(project, run_id)
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as fh:
        run = json.load(fh)
    if not isinstance(run, dict):
        raise ValueError("run.json must be a JSON object")
    return run


def claim_covers(paths: List[str], probe: str, is_dir: bool = False) -> bool:
    """Whether a claim's paths cover a project-relative path. For a directory, also
    whether the claim lies inside it, so removing the directory counts."""
    if any_match(paths, probe):
        return True
    if is_dir:
        prefix = probe.rstrip("/") + "/"
        return any(p.startswith(prefix) for p in paths)
    return False


def paths_conflict(a: List[str], b: List[str]) -> Optional[str]:
    """The first pattern of a that could name a path b also names, or None."""
    for pa in a:
        for pb in b:
            if pa == pb or patterns_overlap(pa, pb) or glob_match(pa, pb) or glob_match(pb, pa):
                return pa
    return None


def other_holder(run: Optional[Dict[str, Any]], agent_id: Optional[str], probe: str, is_dir: bool = False) -> Optional[Dict[str, Any]]:
    """The claim that gives a path to a member other than agent_id, if any."""
    if not run:
        return None
    for claim in run.get("claims", []):
        if claim.get("holder") and claim.get("holder") == agent_id:
            continue
        if claim_covers(claim.get("paths", []), probe, is_dir):
            return claim
    return None


# ------------------------------------------------------- caller tickets
#
# crew.py runs inside a Bash call, where nothing says which agent typed the command.
# The guard does know: it sees agent_id and agent_type for the call. So when the guard
# lets a crew command through, it leaves a ticket naming the caller, and crew.py picks
# up the ticket whose arguments match its own. Two agents sending the identical command
# in the same instant can receive each other's ticket; the board then shows who holds what.

def crew_args(argv: List[str], project: str, cwd: str) -> Optional[List[str]]:
    """The arguments of a crew.py call, or None if the command is something else."""
    for i, word in enumerate(argv[:4]):
        base = os.path.basename(word)
        if base == "crew.py" or (base == "crew" and relative_to_project(word, project, cwd) == LAUNCHER_REL):
            return argv[i + 1:]
    return None


def ticket_key(args: List[str]) -> str:
    return hashlib.sha256("\0".join(args).encode("utf-8", "replace")).hexdigest()[:32]


def tickets_dir(project: str) -> str:
    return os.path.join(runs_dir(project), ".tickets")


def write_ticket(project: str, args: List[str], caller: Dict[str, Any]) -> None:
    folder = tickets_dir(project)
    os.makedirs(folder, exist_ok=True)
    now = time.time()
    for name in os.listdir(folder):  # drop tickets nobody collected
        full = os.path.join(folder, name)
        try:
            if now - os.path.getmtime(full) > TICKET_SECONDS:
                os.unlink(full)
        except OSError:
            pass
    write_json(os.path.join(folder, f"{time.time_ns()}-{os.getpid()}.json"), dict(caller, key=ticket_key(args), at=now))


def take_ticket(project: str, args: List[str]) -> Optional[Dict[str, Any]]:
    """Collect the oldest fresh ticket left for these arguments. Each ticket is used once."""
    folder = tickets_dir(project)
    key = ticket_key(args)
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".json"))
    except OSError:
        return None
    for name in names:
        full = os.path.join(folder, name)
        try:
            with open(full, "r", encoding="utf-8") as fh:
                ticket = json.load(fh)
            if ticket.get("key") != key or time.time() - float(ticket.get("at", 0)) > TICKET_SECONDS:
                continue
            os.unlink(full)  # whoever removes it owns it
        except (OSError, ValueError):
            continue
        return ticket
    return None
