#!/usr/bin/env python3
"""PreToolUse guard for Skeleton Crew.

Reads the hook input on stdin, applies the safety rules and the role rules, and
prints a deny decision when a rule is broken. Safety rules fail closed: if the
guard itself breaks while evaluating one, the call is denied. Role rules fail
open and log the error, so a bug in the plugin can never stop a human working.

Python 3.9+, standard library only. Must stay fast: it runs before every edit
and every shell command.
"""
from __future__ import annotations

import json
import os
import re
import sys
import traceback
from typing import Any, Callable, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crewlib  # noqa: E402

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
READ_TOOLS = {"Read"}

Decision = Tuple[bool, str, str]  # (allowed, rule, reason)
ALLOW: Decision = (True, "", "")

FORCE_PUSH = re.compile(r"(^|\s)(-f|--force|--force-with-lease(=\S*)?|--force-if-includes)(\s|$)")
NO_VERIFY = re.compile(r"(^|\s)(-n|--no-verify)(\s|$)")
PR_MERGE = re.compile(r"^(gh\s+pr\s+merge|glab\s+mr\s+merge|hub\s+merge)\b")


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


# ---------------------------------------------------------------- safety rules

def check_protected_branches(command: str, roster: Dict[str, Any], project: str) -> Decision:
    protected = roster.get("protected_branches", [])
    if not protected:
        return ALLOW
    on_protected = crewlib.branch_is_protected(crewlib.current_branch(project), roster)
    for tokens in crewlib.split_shell(command):
        if not tokens:
            continue
        joined = " ".join(tokens)
        if PR_MERGE.search(joined):
            return (False, "no-merge", "Agents do not merge pull requests. Leave the PR for the lead to merge.")
        if tokens[0] != "git":
            continue
        args = [t for t in tokens[1:] if not t.startswith("-") or t in ("-f", "-d", "-D")]
        opts = [t for t in tokens[1:] if t.startswith("-")]
        if not args:
            continue
        sub = args[0]
        if sub in ("checkout", "switch") and len(args) > 1 and crewlib.branch_is_protected(args[-1], roster):
            on_protected = True
        if sub == "push":
            if FORCE_PUSH.search(" ".join(opts)):
                return (False, "no-force-push", "Force pushes are blocked for agents. Push a new commit instead.")
            if "--delete" in opts or "-d" in opts:
                for name in args[1:]:
                    if crewlib.branch_is_protected(name, roster):
                        return (False, "protected-branch", f"Deleting protected branch '{name}' is blocked.")
            targets = []
            for name in args[2:]:  # git push <remote> <refspec>...
                dst = name.split(":")[-1].lstrip("+")
                dst = dst.replace("refs/heads/", "")
                targets.append(dst)
            if len(args) == 1 or (len(args) == 2 and on_protected):
                if on_protected:
                    return (False, "protected-branch", "Pushing the current branch is blocked: it is a protected branch. Create a feature branch and open a pull request.")
            for dst in targets:
                if dst == "HEAD":
                    if on_protected:
                        return (False, "protected-branch", "Pushing HEAD is blocked: the current branch is protected.")
                elif crewlib.branch_is_protected(dst, roster):
                    return (False, "protected-branch", f"Pushing to protected branch '{dst}' is blocked. Open a pull request instead.")
        elif sub == "merge" and on_protected:
            return (False, "no-merge", "Merging into a protected branch is blocked. Open a pull request and let the lead merge.")
        elif sub == "branch" and ("-D" in tokens or "-d" in tokens):
            for name in args[1:]:
                if crewlib.branch_is_protected(name, roster):
                    return (False, "protected-branch", f"Deleting protected branch '{name}' is blocked.")
        elif sub == "reset" and on_protected and "--hard" in opts:
            return (False, "protected-branch", "A hard reset on a protected branch is blocked.")
    return ALLOW


def check_commit_policy(command: str, roster: Dict[str, Any], agent_type: Optional[str]) -> Decision:
    for tokens in crewlib.split_shell(command):
        if len(tokens) < 2 or tokens[0] != "git":
            continue
        sub = next((t for t in tokens[1:] if not t.startswith("-")), "")
        if sub == "commit" and not roster.get("agents_may_commit", True):
            return (False, "commit-policy", "This project does not let agents commit. Leave the changes in the working tree and report them; the lead commits.")
        if sub == "push" and not roster.get("agents_may_push", True):
            return (False, "push-policy", "This project does not let agents push. The lead pushes after review.")
        if sub in ("commit", "push") and NO_VERIFY.search(" ".join(tokens)):
            return (False, "no-verify", "--no-verify skips the project's own git hooks and is blocked.")
    return ALLOW


def check_blocked_commands(command: str, roster: Dict[str, Any]) -> Decision:
    for pattern in roster.get("blocked_commands", []):
        if re.search(pattern, command):
            return (False, "blocked-command", f"This command matches the project's blocked list ({pattern}). It is a deploy, destroy or production action that only the lead may run.")
    return ALLOW


def check_deny_read(tool_name: str, tool_input: Dict[str, Any], roster: Dict[str, Any], project: str) -> Decision:
    patterns = roster.get("deny_read", [])
    if not patterns:
        return ALLOW
    candidates: List[str] = []
    if tool_name == "Bash":
        candidates = crewlib.path_like_tokens(tool_input.get("command", ""))
    elif tool_name in EDIT_TOOLS or tool_name in READ_TOOLS:
        p = tool_path(tool_name, tool_input)
        if p:
            candidates = [p]
    for cand in candidates:
        rel = crewlib.relative_to_project(cand, project)
        if rel is None:
            continue
        if crewlib.any_match(patterns, rel):
            return (False, "deny-read", f"'{rel}' matches the project's deny_read list (secrets and credentials). Agents do not read or write these files.")
    return ALLOW


def check_human_only(tool_name: str, tool_input: Dict[str, Any], agent_type: Optional[str], project: str) -> Decision:
    """Agents may not change the files that define their own limits."""
    if not agent_type:
        return ALLOW
    candidates: List[str] = []
    if tool_name in EDIT_TOOLS:
        p = tool_path(tool_name, tool_input)
        if p:
            candidates = [p]
    elif tool_name == "Bash":
        command = tool_input.get("command", "")
        if re.search(r"(^|\s)(rm|mv|cp|tee|sed|truncate|>|>>)(\s|$)", command) or re.search(r"\s-i\b", command):
            candidates = crewlib.path_like_tokens(command)
    for cand in candidates:
        rel = crewlib.relative_to_project(cand, project)
        if rel in crewlib.HUMAN_ONLY_FILES or (rel and rel.startswith(".crew/approvals/")):
            return (False, "human-only", f"'{rel}' is maintained by the lead, not by agents. Ask the lead to change it.")
    return ALLOW


# ------------------------------------------------------------------ role rules

def check_role_edit(tool_name: str, tool_input: Dict[str, Any], role_name: Optional[str], role: Dict[str, Any],
                    roster: Dict[str, Any], project: str, exists: Callable[[str], bool]) -> Decision:
    if role_name is None or tool_name not in EDIT_TOOLS:
        return ALLOW
    p = tool_path(tool_name, tool_input)
    rel = crewlib.relative_to_project(p or "", project)
    if rel is None:
        return (False, "ownership", "Edits outside the project directory are blocked for crew agents.")
    if rel.startswith(".crew/") and not rel.startswith(".crew/approvals/") and rel != ".crew/roster.json":
        return ALLOW
    test_paths = roster.get("test_paths", [])
    is_test = crewlib.any_match(test_paths, rel) if test_paths else False
    if role_name == "reviewer":
        return (False, "reviewer-read-only", "The reviewer does not edit code. Write findings in the review instead.")
    if role_name == "tester":
        if is_test or not test_paths:
            return ALLOW
        return (False, "tests-only", f"The tester edits tests only. '{rel}' is not under test_paths. Report the failure to the builder instead of fixing it.")
    owns = role.get("owns", [])
    if is_test and not roster.get("builders_may_edit_tests", False):
        if tool_name == "Write" and not exists(os.path.join(project, rel)):
            return ALLOW  # adding a new test is fine
        return (False, "test-integrity", f"'{rel}' is an existing test. Builders may add tests but not change or remove them; the tester owns them. If the test is wrong, say so in your report.")
    if owns and not crewlib.any_match(owns, rel):
        return (False, "ownership", f"'{rel}' is outside the paths the {role_name} role owns ({', '.join(owns)}). Report what needs changing there instead of editing it.")
    return ALLOW


def check_role_bash(command: str, role_name: Optional[str], role: Dict[str, Any], roster: Dict[str, Any], project: str) -> Decision:
    """Light check for destructive shell operations on files a role does not own."""
    if role_name is None:
        return ALLOW
    destructive = re.search(r"(^|\s)(rm|git\s+rm|mv|truncate)(\s|$)", command)
    if not destructive:
        return ALLOW
    test_paths = roster.get("test_paths", [])
    owns = role.get("owns", [])
    for cand in crewlib.path_like_tokens(command):
        rel = crewlib.relative_to_project(cand, project)
        if rel is None or rel.startswith(".crew/"):
            continue
        if role_name == "reviewer":
            return (False, "reviewer-read-only", "The reviewer does not change files.")
        if test_paths and crewlib.any_match(test_paths, rel) and not roster.get("builders_may_edit_tests", False) and role_name != "tester":
            return (False, "test-integrity", f"Removing or moving test file '{rel}' is blocked for builders.")
        if role_name == "tester" and test_paths and not crewlib.any_match(test_paths, rel):
            return (False, "tests-only", f"The tester may not remove or move '{rel}'.")
        if role_name not in ("tester", "reviewer") and owns and not crewlib.any_match(owns, rel):
            return (False, "ownership", f"'{rel}' is outside the paths the {role_name} role owns.")
    return ALLOW


# --------------------------------------------------------------------- driver

def decide(hook_input: Dict[str, Any], roster: Dict[str, Any], project: str,
           exists: Callable[[str], bool] = os.path.exists) -> Decision:
    tool_name = hook_input.get("tool_name", "")
    tool_input = hook_input.get("tool_input", {}) or {}
    agent_type = hook_input.get("agent_type") or None
    command = tool_input.get("command", "") if tool_name == "Bash" else ""

    # Safety rules: any failure inside them denies the call.
    try:
        if tool_name == "Bash":
            for check in (
                lambda: check_protected_branches(command, roster, project),
                lambda: check_commit_policy(command, roster, agent_type),
                lambda: check_blocked_commands(command, roster),
            ):
                d = check()
                if not d[0]:
                    return d
        d = check_deny_read(tool_name, tool_input, roster, project)
        if not d[0]:
            return d
        d = check_human_only(tool_name, tool_input, agent_type, project)
        if not d[0]:
            return d
    except Exception as exc:  # fail closed
        crewlib.log_line(project, "ERROR safety-rule " + repr(exc) + " " + traceback.format_exc().splitlines()[-1])
        return (False, "guard-error", f"The guard hit an internal error while checking a safety rule and denied the call to be safe: {exc!r}. Tell the lead; see .crew/guard.log.")

    # Role rules: a failure here allows the call and logs it.
    try:
        role_name, role = agent_role(agent_type, roster)
        d = check_role_edit(tool_name, tool_input, role_name, role, roster, project, exists)
        if not d[0]:
            return d
        if tool_name == "Bash":
            d = check_role_bash(command, role_name, role, roster, project)
            if not d[0]:
                return d
    except Exception as exc:  # fail open
        crewlib.log_line(project, "ERROR role-rule " + repr(exc))
    return ALLOW


def main() -> int:
    try:
        hook_input = crewlib.read_json_stdin()
    except Exception as exc:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                          "permissionDecisionReason": f"Skeleton Crew guard could not read the hook input: {exc!r}"}}))
        return 0
    project = crewlib.project_dir(hook_input)
    try:
        roster = crewlib.load_roster(project)
    except Exception as exc:
        crewlib.log_line(project, "ERROR roster " + repr(exc))
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                          "permissionDecisionReason": f".crew/roster.json could not be loaded ({exc!r}). Fix it or remove it; the guard denies tool calls until then."}}))
        return 0
    allowed, rule, reason = decide(hook_input, roster, project)
    agent = hook_input.get("agent_type") or "main"
    tool = hook_input.get("tool_name", "?")
    if allowed:
        return 0
    crewlib.log_line(project, f"DENY rule={rule} agent={agent} tool={tool} reason={reason}")
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                      "permissionDecisionReason": f"[skeleton-crew:{rule}] {reason}"}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
