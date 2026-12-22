#!/usr/bin/env python3
"""Skeleton Crew event hooks: keep the board in step with members starting and stopping.

  SubagentStart  a crew member seen for the first time in an open run is recorded and told
                 the state of the run and the tasks for its role.
  SubagentStop   a crew subagent that stops while it still holds a task is sent back once
                 to finish or release it; the second time the task and its files are freed.
  TeammateIdle   the same for an agent-team teammate that goes idle.

These hooks are a convenience, not a safety rule: any error here is logged and the event
goes ahead. The rules that deny tool calls are in guard.py.

Python 3.9+, standard library only.
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crewlib  # noqa: E402


def handle(hook_input: Dict[str, Any], project: str) -> Optional[Dict[str, Any]]:
    """Returns None to let the event go ahead, {'context': text} to add context for the
    member, or {'send_back': text} to keep it working."""
    event = hook_input.get("hook_event_name")
    if event not in ("SubagentStart", "SubagentStop", "TeammateIdle"):
        return None
    if crewlib.load_run(project) is None:
        return None  # no open run: nothing to keep in step, and no further work on this call
    import crew   # noqa: E402  (loaded only when a run is open)
    import guard  # noqa: E402
    roster = crewlib.load_roster(project)
    if event == "TeammateIdle" and not hook_input.get("agent_type"):
        hook_input = dict(hook_input, agent_type=hook_input.get("teammate_name"))
    agent_id, agent_type = hook_input.get("agent_id"), hook_input.get("agent_type")
    if not agent_id or not agent_type:
        return None
    caller = guard.caller_identity(hook_input, roster, project)
    if caller["role"] in (None, "lead"):
        return None  # not a crew member
    teammate = crewlib.is_teammate_id(agent_id, agent_type)
    if event == "SubagentStart":
        text = crew.member_started(project, caller)
        return {"context": text} if text else None
    if event == "SubagentStop" and teammate:
        return None  # a teammate's turn ended; TeammateIdle follows and handles it
    # stop_hook_active means this stop already follows a send-back: do not loop.
    can_send_back = not hook_input.get("stop_hook_active")
    text = crew.member_stopped(project, caller, can_send_back)
    return {"send_back": text} if text else None


def main() -> int:
    project = ""
    try:
        hook_input = crewlib.read_json_stdin()
        project = crewlib.project_dir(hook_input)
        if not os.path.isfile(os.path.join(project, crewlib.ROSTER_REL)):
            return 0
        result = handle(hook_input, project)
    except Exception as exc:  # fail open
        if project:
            try:
                crewlib.log_line(project, "ERROR event " + repr(exc))
            except Exception:
                pass
        return 0
    if not result:
        return 0
    event = hook_input.get("hook_event_name")
    if "context" in result:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": result["context"]}}))
        return 0
    crewlib.log_line(project, f"NOTE {event} agent={hook_input.get('agent_type')} agent_id={hook_input.get('agent_id')} sent back: still holds a task")
    if event == "TeammateIdle":
        print(result["send_back"], file=sys.stderr)  # exit 2 keeps the teammate working, with this as feedback
        return 2
    print(json.dumps({"decision": "block", "reason": result["send_back"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
