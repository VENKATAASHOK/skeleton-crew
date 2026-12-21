---
name: doctor
description: Check that the Skeleton Crew policy is actually in force in this repository. Reports whether the roster is valid, whether the role agents exist, whether the permission deny rules are in a settings file, whether the sandbox is on, any allow rule that pre-approves a blocked command, and paths no role owns.
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/doctor.py" *), Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/scan_repo.py" --project * --merge-settings *)
---
# Check the policy is in force

Run:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/doctor.py" --project "$PWD"
```

Show the report to the lead as it is. For each FAIL or WARN line, say in one sentence what to do about it.

If deny rules are missing, offer to add them and ask whether they belong in the shared `.claude/settings.json` or the private `.claude/settings.local.json`. After a yes, run:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/scan_repo.py" --project "$PWD" --merge-settings project
```

Do not edit settings files by hand, and do not remove an allow rule yourself; show the lead the rule and let them decide.

To confirm that role rules reach subagents and agent-team teammates, the lead can add `"trace": true` to `.crew/roster.json`, have a `crew-*` agent make one edit, and read `.crew/guard.log`: each line shows the `agent_type` Claude Code passed and the role it mapped to. Remove the flag afterwards.
