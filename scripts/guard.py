#!/usr/bin/env python3
"""PreToolUse guard for Skeleton Crew.

Reads the hook input on stdin, applies the safety rules and the role rules, and
prints a deny decision when a rule is broken. Safety rules fail closed: if the
guard itself breaks while evaluating one, the call is denied. Role rules fail
open and log the error, so a bug in the plugin can never stop a human working.

File-tool rules (Edit, Write, Read) are exact. Shell rules are best effort: the
command is parsed, not executed, so anything decided at run time is invisible.
See shellparse.py for what is and is not followed.

Python 3.9+, standard library only. Must stay fast: it runs before every edit
and every shell command.
"""
from __future__ import annotations

import glob
import json
import os
import re
import sys
import traceback
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crewlib  # noqa: E402
import shellparse  # noqa: E402
from shellparse import Cmd  # noqa: E402

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
READ_TOOLS = {"Read"}

Decision = Tuple[bool, str, str]  # (allowed, rule, reason)
ALLOW: Decision = (True, "", "")

FORCE_LONG = {"--force", "--force-with-lease", "--force-if-includes", "--mirror"}
PR_HOSTS = {"gh", "glab", "hub", "curl", "wget", "http", "https", "xh"}
MERGE_ENDPOINT = re.compile(r"/(pulls|pull-requests|pullrequests|merge_requests)/[^/\s]+/merge\b")
MUTATING = re.compile(r"^(-X|--request|--method|-f|-F|-d|--data.*|--field|--raw-field|--json|--input)$|^-X(PUT|POST)$", re.I)
MESSAGE_COMMANDS = {"echo", "printf"}
# Inline interpreter code that writes or removes files, e.g. python3 -c "open('x', 'w')".
WRITE_HINT = re.compile(r"""['"][wax]b?\+?['"]|write|unlink|remove|rmtree|rename|truncate|copy|move|mkdir|touch""", re.I)
# git subcommands that change the working tree, the index or history. The reviewer runs none of them.
GIT_MUTATING = {"commit", "add", "rm", "mv", "reset", "restore", "stash", "apply", "am", "cherry-pick", "revert",
                "rebase", "merge", "pull", "clean", "push", "tag"}
GLOB_CHARS = re.compile(r"[*?\[]")


def agent_role(agent_type: Optional[str], roster: Dict[str, Any]) -> Tuple[Optional[str], Dict[str, Any]]:
    """Map a hook's agent_type to (role name, role config). Unknown agents map to (None, {})."""
    if not agent_type:
        return None, {}
    short = agent_type.split(":")[-1]
    for name, role in roster.get("roles", {}).items():
        agent = role.get("agent")
        if agent and (agent == agent_type or agent == short):
            return name, role
    return None, {}


def tool_path(tool_name: str, tool_input: Dict[str, Any]) -> Optional[str]:
    for key in ("file_path", "notebook_path", "path"):
        value = tool_input.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def expand_globs(raw: str, cwd: str) -> List[str]:
    """What a shell would expand a word to. A word that matches nothing stays as written."""
    if not GLOB_CHARS.search(raw):
        return [raw]
    try:
        matches = glob.glob(os.path.join(cwd, os.path.expanduser(raw)))[:200]
    except (OSError, re.error):
        matches = []
    return matches or [raw]


# ---------------------------------------------------------------- safety rules

def is_pr_merge(cmd: Cmd) -> bool:
    name = cmd.name
    if name in ("gh", "glab", "hub"):
        _, _, pos = shellparse.parse_args(cmd.argv[1:], ("--repo", "--hostname"), "R")
        if pos[:2] in (["pr", "merge"], ["mr", "merge"]) or (name == "hub" and pos[:1] == ["merge"]):
            return True
    if name in PR_HOSTS and any(MERGE_ENDPOINT.search(a) for a in cmd.argv[1:]):
        return any(MUTATING.match(a) for a in cmd.argv[1:])
    return False


def check_git(cmds: List[Cmd], roster: Dict[str, Any], agent_type: Optional[str]) -> Decision:
    """Protected branches, merging, force pushes, and the commit and push policy."""
    switched: Dict[str, str] = {}  # repository directory -> branch checked out earlier in this command

    def branch(repo: str) -> Optional[str]:
        return switched.get(repo) or crewlib.current_branch(repo)

    def protected(name: Optional[str]) -> bool:
        return crewlib.branch_is_protected(name, roster)

    for cmd in cmds:
        if is_pr_merge(cmd):
            return (False, "no-merge", "Agents do not merge pull requests. Leave the PR for the lead to merge.")
        parts = shellparse.git_parts(cmd)
        if not parts:
            if len(cmd.argv) > 1 and cmd.argv[0].startswith(("$", "`")):
                # The command name is decided at run time. Judge the rest as if it were git.
                d = check_git([Cmd(["git"] + cmd.argv[1:], cmd.redirects, cmd.cwd)], roster, agent_type)
                if not d[0]:
                    return (False, d[1], "The command name is held in a variable or substitution, and as a git command this is blocked. Write the command out plainly. " + d[2])
            continue
        sub, rest, repo = parts
        if sub in ("commit", "push", "merge") and any(a.lower().startswith("core.hookspath=") for a in cmd.argv):
            return (False, "no-verify", "Overriding core.hooksPath skips the project's own git hooks and is blocked.")
        if sub == "commit":
            if not roster.get("agents_may_commit", True):
                return (False, "commit-policy", "This project does not let agents commit. Leave the changes in the working tree and report them; the lead commits.")
            longs, shorts, _ = shellparse.parse_args(rest, ("--message", "--file", "--author", "--date", "--reuse-message", "--reedit-message", "--fixup", "--squash", "--template", "--cleanup", "--trailer", "--pathspec-from-file"), "mFCct")
            if "--no-verify" in longs or "n" in shorts:
                return (False, "no-verify", "--no-verify skips the project's own git hooks and is blocked.")
        elif sub in ("checkout", "switch"):
            if "--" in rest:
                continue  # restoring files, not switching
            _, _, pos = shellparse.parse_args(rest)
            if pos:
                switched[repo] = pos[0]  # the branch switched to, or the new branch name after -b / -c
        elif sub == "push":
            if not roster.get("agents_may_push", True):
                return (False, "push-policy", "This project does not let agents push. The lead pushes after review.")
            longs, shorts, pos = shellparse.parse_args(rest, ("--repo", "--push-option", "--receive-pack", "--exec"), "o")
            if "--no-verify" in longs:
                return (False, "no-verify", "--no-verify skips the project's own git hooks and is blocked.")
            if "--dry-run" in longs or "n" in shorts:
                continue
            refspecs = pos[1:]
            if "f" in shorts or any(l in FORCE_LONG for l in longs) or any(r.startswith("+") for r in refspecs):
                return (False, "no-force-push", "Force pushes are blocked for agents. Push a new commit instead.")
            if not roster.get("protected_branches"):
                continue
            if any(l in ("--all", "--branches") for l in longs):
                return (False, "protected-branch", "Pushing every branch would push the protected ones too. Push the feature branch by name.")
            deleting = "--delete" in longs or "d" in shorts
            current = branch(repo)
            if not refspecs:
                if "--tags" not in longs and protected(current):
                    return (False, "protected-branch", "Pushing the current branch is blocked: it is a protected branch. Create a feature branch and open a pull request.")
                continue
            for spec in refspecs:
                if spec == "tag":
                    break
                src, sep, dst = spec.partition(":")
                if not sep:
                    dst = src
                if dst.startswith("refs/tags/"):
                    continue
                if dst.startswith("refs/heads/"):
                    dst = dst[len("refs/heads/"):]
                if dst in ("HEAD", "@"):
                    dst = current or ""
                if protected(dst):
                    if deleting or (sep and not src):
                        return (False, "protected-branch", f"Deleting protected branch '{dst}' is blocked.")
                    return (False, "protected-branch", f"Pushing to protected branch '{dst}' is blocked. Open a pull request instead.")
        elif sub == "merge":
            longs, _, _ = shellparse.parse_args(rest)
            if any(l in ("--abort", "--continue", "--quit") for l in longs):
                continue
            if protected(branch(repo)):
                return (False, "no-merge", "Merging into a protected branch is blocked. Open a pull request and let the lead merge.")
        elif sub == "branch":
            longs, shorts, pos = shellparse.parse_args(rest)
            if any(ch in shorts for ch in "dDfM") or "--delete" in longs or "--force" in longs:
                for name in pos[:1] if ("f" in shorts or "M" in shorts or "--force" in longs) and not any(ch in shorts for ch in "dD") else pos:
                    if protected(name):
                        return (False, "protected-branch", f"Deleting or moving protected branch '{name}' is blocked.")
        elif sub == "reset":
            longs, _, _ = shellparse.parse_args(rest)
            if "--hard" in longs and protected(branch(repo)):
                return (False, "protected-branch", "A hard reset on a protected branch is blocked.")
        elif sub == "symbolic-ref":
            _, _, pos = shellparse.parse_args(rest, (), "m")
            if len(pos) == 2 and pos[0] == "HEAD" and pos[1].startswith("refs/heads/"):
                switched[repo] = pos[1][len("refs/heads/"):]
        elif sub == "update-ref":
            _, _, pos = shellparse.parse_args(rest, (), "m")
            refs = pos[:1]
            fed = cmd.heredoc or next((t for op, t in cmd.redirects if op == "<<<"), None)
            if fed:  # git update-ref --stdin reads 'update <ref> <new>' lines
                refs += re.findall(r"refs/heads/\S+", fed)
            for ref in refs:
                name = (branch(repo) or "") if ref in ("HEAD", "@") else ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ""
                if protected(name):
                    return (False, "protected-branch", f"Moving or deleting protected branch '{name}' with update-ref is blocked. Open a pull request instead.")
    return ALLOW


def command_forms(cmd: Cmd) -> List[str]:
    """Spellings of one command to test a blocked pattern against: as written, and the
    command name with each of its plain arguments, so options in between do not hide it."""
    argv = cmd.argv
    name = cmd.name
    forms = [" ".join(argv)]
    if name != argv[0]:
        forms.append(" ".join([name] + argv[1:]))
    plain = [a for a in argv[1:] if not a.startswith("-")][:10]
    for i, word in enumerate(plain):
        forms.append(f"{name} {word}")
        if i + 1 < len(plain):
            forms.append(f"{name} {word} {plain[i + 1]}")
    return forms


def check_blocked_commands(cmds: List[Cmd], roster: Dict[str, Any], project: str) -> Decision:
    """A pattern counts only when the match begins at the command itself, so a commit
    message or a search string that mentions a blocked command is left alone."""
    patterns = [re.compile(p) for p in roster.get("blocked_commands", [])]
    scripts = roster.get("blocked_scripts", [])
    for cmd in cmds:
        if not cmd.argv:
            continue
        for form in command_forms(cmd):
            head = len(form.split(" ", 1)[0])
            for regex in patterns:
                m = regex.search(form)
                if m and m.start() < max(head, 1):
                    return (False, "blocked-command", f"This command matches the project's blocked list ({regex.pattern}). It is a deploy, destroy or production action that only the lead may run.")
        if scripts:
            rel = crewlib.relative_to_project(cmd.argv[0], project, cmd.cwd)
            if rel and crewlib.any_match(scripts, rel):
                return (False, "blocked-command", f"'{rel}' is on the project's blocked list: it runs a deploy, destroy or production action that only the lead may run.")
    return ALLOW


def read_candidates(cmd: Cmd) -> List[str]:
    """Words of a command that may name a file it reads or writes."""
    if cmd.name in MESSAGE_COMMANDS:
        words: List[str] = []
    else:
        words = list(cmd.argv)
        parts = shellparse.git_parts(cmd)
        if parts and parts[0] in ("commit", "tag", "merge", "notes", "stash"):
            skip = False
            kept = []
            for a in words:
                if skip:
                    skip = False
                    continue
                if a in ("-m", "--message"):
                    skip = True
                    continue
                kept.append(a)
            words = kept
    words += [t for _, t in cmd.redirects]
    code = shellparse.inline_code(cmd)
    if code:
        words += shellparse.string_literals(code)
    out: List[str] = []
    for w in words:
        if not w or (w.startswith("-") and "=" not in w):
            continue
        variants = [w]
        if "=" in w:
            variants.append(w.split("=", 1)[1])
        if ":" in w:
            variants.append(w.rsplit(":", 1)[1])
        if w.startswith("@"):
            variants.append(w[1:])
        for v in variants:
            if v and ("/" in v or "." in v or GLOB_CHARS.search(v) or os.path.islink(os.path.join(cmd.cwd, v))):
                out.append(v)
    return out


def check_deny_read(tool_name: str, tool_input: Dict[str, Any], cmds: List[Cmd], roster: Dict[str, Any],
                    project: str, cwd: str) -> Decision:
    patterns = roster.get("deny_read", [])
    if not patterns:
        return ALLOW
    candidates: List[Tuple[str, str]] = []  # (path, directory it is relative to)
    if tool_name == "Bash":
        for cmd in cmds:
            for raw in read_candidates(cmd):
                candidates.extend((p, cmd.cwd) for p in expand_globs(raw, cmd.cwd))
    elif tool_name in EDIT_TOOLS or tool_name in READ_TOOLS:
        p = tool_path(tool_name, tool_input)
        if p:
            candidates = [(p, cwd)]
    elif tool_name == "Grep":
        p = tool_input.get("path")
        if isinstance(p, str) and p:
            candidates.append((p, cwd))
        g = tool_input.get("glob")
        if isinstance(g, str) and g:
            base = p if isinstance(p, str) and p and os.path.isdir(os.path.join(cwd, p)) else cwd
            candidates.extend((v, base) for v in (g, g.replace("*", "")) if v)
    for cand, base in candidates:
        rel = crewlib.relative_to_project(cand, project, base)
        if rel is None or rel.endswith(crewlib.SAFE_SUFFIXES):
            continue
        if crewlib.any_match(patterns, rel):
            return (False, "deny-read", f"'{rel}' matches the project's deny_read list (secrets and credentials). Agents do not read or write these files.")
    return ALLOW


def check_human_only(tool_name: str, tool_input: Dict[str, Any], cmds: List[Cmd], agent_type: Optional[str],
                     project: str, cwd: str) -> Decision:
    """Subagents may not change the files that define their own limits. The main
    session may, because that is where the lead works."""
    if not agent_type:
        return ALLOW
    candidates: List[Tuple[str, str]] = []
    if tool_name in EDIT_TOOLS:
        p = tool_path(tool_name, tool_input)
        if p:
            candidates = [(p, cwd)]
    elif tool_name == "Bash":
        for cmd in cmds:
            targets, _ = shellparse.write_targets(cmd)
            code = shellparse.inline_code(cmd)
            if code:
                targets = targets + shellparse.string_literals(code)
            for raw in targets:
                candidates.extend((p, cmd.cwd) for p in expand_globs(raw, cmd.cwd))
    for cand, base in candidates:
        rel = crewlib.relative_to_project(cand, project, base)
        if rel in crewlib.HUMAN_ONLY_FILES:
            return (False, "human-only", f"'{rel}' is maintained by the lead, not by agents. Ask the lead to change it.")
    return ALLOW


# ------------------------------------------------------------------ role rules

def contains_tests(project: str, rel: str, test_paths: List[str]) -> bool:
    """Whether a directory holds test files. Bounded, so a huge tree cannot slow the guard."""
    seen = 0
    root = os.path.join(project, rel)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in (".git", "node_modules", ".venv", "__pycache__")]
        for name in filenames:
            seen += 1
            if seen > 4000:
                return False
            file_rel = os.path.relpath(os.path.join(dirpath, name), project).replace(os.sep, "/")
            if crewlib.any_match(test_paths, file_rel):
                return True
    return False


def judge_write(role_name: str, role: Dict[str, Any], roster: Dict[str, Any], project: str,
                rel: str, is_dir: bool = False, removes: bool = False) -> Decision:
    """Whether a role may create, change or remove one project-relative path."""
    if role_name == "reviewer":
        return (False, "reviewer-read-only", "The reviewer does not change files. Write findings in the review instead.")
    probe = rel.rstrip("/") + "/" if is_dir else rel
    test_paths = roster.get("test_paths", [])
    is_test = crewlib.any_match(test_paths, probe) if test_paths else False
    if role_name == "tester":
        if is_test or not test_paths:
            return ALLOW
        return (False, "tests-only", f"The tester edits tests only. '{rel}' is not under test_paths. Report the failure to the builder instead of fixing it.")
    if not roster.get("builders_may_edit_tests", False) and test_paths:
        if is_test and crewlib.established_test(project, rel, roster):
            return (False, "test-integrity", f"'{rel}' is an existing test. Builders may add tests but not change or remove ones that were already there; the tester owns them. If the test is wrong, say so in your report.")
        if is_dir and removes and not is_test and contains_tests(project, rel, test_paths):
            return (False, "test-integrity", f"'{rel}' contains tests. Builders do not remove or move existing tests.")
    owns = role.get("owns", [])
    if owns and not crewlib.any_match(owns, probe):
        return (False, "ownership", f"'{rel}' is outside the paths the {role_name} role owns ({', '.join(owns)}). Report what needs changing there instead of editing it.")
    return ALLOW


def scratch(rel: str) -> bool:
    """.crew/ is shared working space for notes and reports, apart from the roster."""
    return rel.startswith(".crew/") and rel not in crewlib.HUMAN_ONLY_FILES


def check_role_edit(tool_name: str, tool_input: Dict[str, Any], role_name: Optional[str], role: Dict[str, Any],
                    roster: Dict[str, Any], project: str, cwd: str) -> Decision:
    if role_name is None or tool_name not in EDIT_TOOLS:
        return ALLOW
    rel = crewlib.relative_to_project(tool_path(tool_name, tool_input) or "", project, cwd)
    if rel is None:
        return (False, "ownership", "Edits outside the project directory are blocked for crew agents.")
    if scratch(rel):
        return ALLOW
    return judge_write(role_name, role, roster, project, rel)


def check_role_bash(cmds: List[Cmd], role_name: Optional[str], role: Dict[str, Any], roster: Dict[str, Any], project: str) -> Decision:
    """Ownership, tests-only, read-only and test integrity for files a shell command writes."""
    if role_name is None:
        return ALLOW
    for cmd in cmds:
        targets, removes = shellparse.write_targets(cmd)
        code = shellparse.inline_code(cmd)
        if code and WRITE_HINT.search(code):
            targets = targets + [lit for lit in shellparse.string_literals(code) if "/" in lit or "." in lit]
        if role_name == "reviewer":
            parts = shellparse.git_parts(cmd)
            if cmd.name == "patch" or (parts and parts[0] in GIT_MUTATING and not (parts[0] == "stash" and parts[1][:1] in (["list"], ["show"]))):
                return (False, "reviewer-read-only", "The reviewer does not change files, the index or history. Write findings in the review instead.")
        patched = shellparse.patch_targets(cmd)
        if patched is not None and patched[0] is None:
            return (False, "tests-only" if role_name == "tester" else "ownership",
                    "This patch cannot be read before it is applied (it comes from a pipe or a missing file), so the paths it changes cannot be checked. Save it to a file and apply that file.")
        for raw in targets:
            for path in expand_globs(raw, cmd.cwd):
                rel = crewlib.relative_to_project(path, project, cmd.cwd)
                if rel is None or scratch(rel):
                    continue  # outside the project (temp files, /dev/null) or shared notes
                is_dir = raw.endswith("/") or os.path.isdir(os.path.join(project, rel))
                d = judge_write(role_name, role, roster, project, rel, is_dir, removes)
                if not d[0]:
                    return d
    return ALLOW


# --------------------------------------------------------------------- driver

def decide(hook_input: Dict[str, Any], roster: Dict[str, Any], project: str) -> Decision:
    tool_name = hook_input.get("tool_name", "")
    tool_input = hook_input.get("tool_input", {}) or {}
    agent_type = hook_input.get("agent_type") or None
    cwd = hook_input.get("cwd") or project
    if not os.path.isabs(cwd):
        cwd = project

    # Safety rules: any failure inside them denies the call.
    try:
        cmds: List[Cmd] = []
        if tool_name == "Bash":
            cmds = shellparse.commands(tool_input.get("command", "") or "", cwd)
            for check in (
                lambda: check_git(cmds, roster, agent_type),
                lambda: check_blocked_commands(cmds, roster, project),
            ):
                d = check()
                if not d[0]:
                    return d
        elif tool_name.startswith("mcp__"):
            low = tool_name.lower()
            if "merge" in low and re.search(r"pull|merge_request|mergerequest|(^|_)(pr|mr)(_|$)", low):
                return (False, "no-merge", "Agents do not merge pull requests. Leave the PR for the lead to merge.")
        d = check_deny_read(tool_name, tool_input, cmds, roster, project, cwd)
        if not d[0]:
            return d
        d = check_human_only(tool_name, tool_input, cmds, agent_type, project, cwd)
        if not d[0]:
            return d
    except Exception as exc:  # fail closed
        crewlib.log_line(project, "ERROR safety-rule " + repr(exc) + " " + traceback.format_exc().splitlines()[-1])
        return (False, "guard-error", f"The guard hit an internal error while checking a safety rule and denied the call to be safe: {exc!r}. Tell the lead; see .crew/guard.log.")

    # Role rules: a failure here allows the call and logs it.
    try:
        role_name, role = agent_role(agent_type, roster)
        d = check_role_edit(tool_name, tool_input, role_name, role, roster, project, cwd)
        if not d[0]:
            return d
        if tool_name == "Bash":
            d = check_role_bash(cmds, role_name, role, roster, project)
            if not d[0]:
                return d
    except Exception as exc:  # fail open
        crewlib.log_line(project, "ERROR role-rule " + repr(exc))
    return ALLOW


def deny(reason: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                      "permissionDecisionReason": reason}}))


def main() -> int:
    try:
        hook_input = crewlib.read_json_stdin()
    except Exception as exc:
        deny(f"Skeleton Crew guard could not read the hook input: {exc!r}")
        return 0
    project = crewlib.project_dir(hook_input)
    try:
        roster = crewlib.load_roster(project)
    except Exception as exc:
        crewlib.log_line(project, "ERROR roster " + repr(exc))
        deny(f".crew/roster.json could not be loaded ({exc!r}). Fix it or remove it; the guard denies tool calls until then.")
        return 0
    agent = hook_input.get("agent_type") or "main"
    tool = hook_input.get("tool_name", "?")
    role_name = agent_role(hook_input.get("agent_type"), roster)[0]
    if roster.get("trace") or os.environ.get("SKELETON_CREW_TRACE"):
        # Shows what identity Claude Code passes for each call, to confirm role rules apply.
        crewlib.log_line(project, f"TRACE tool={tool} agent_type={hook_input.get('agent_type')!r} role={role_name} "
                                  f"agent_id={hook_input.get('agent_id')!r} fields={','.join(sorted(hook_input))}")
    allowed, rule, reason = decide(hook_input, roster, project)
    if allowed:
        return 0
    crewlib.log_line(project, f"DENY rule={rule} agent={agent} tool={tool} reason={reason}")
    deny(f"[skeleton-crew:{rule}] {reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
