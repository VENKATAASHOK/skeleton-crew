---
name: doctor
description: Check that Skeleton Crew is set up correctly in this repository. Reports Python and git versions, whether the roster is valid, whether the agent files exist, whether the recommended permission deny rules are present, and any allow rules that conflict with the blocked commands.
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/doctor.py" *)
---
# Check the crew setup

Run:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/doctor.py" --project "$PWD"
```

Show the report to the lead as it is. For each FAIL or WARN line, say in one sentence what to do about it. Do not change settings files yourself; show the lead the exact JSON and let them paste it.
