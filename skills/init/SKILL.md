---
name: init
description: Scan this repository and set up a Skeleton Crew team. Proposes builder roles by area with the files that justify each one, the test and check commands found, protected branches, blocked deploy commands and secret paths. Writes nothing until the lead accepts.
argument-hint: "[--verify] [--roles backend,ui]"
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/scan_repo.py" *)
---
# Set up a crew for this repository

You are helping the lead adopt Skeleton Crew here. Propose, let them decide, then apply. Never write before they accept.

1. Run the scan and show the proposal as it comes out, without summarising it away:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/scan_repo.py" --project "$PWD" $ARGUMENTS
   ```

   If the lead passed `--verify`, the check commands are executed and marked verified or failed. Mention failed ones explicitly; a failed check is still proposed but the lead should know.

2. If the scan found no components, this is an empty or unusual repository. Ask the lead, in one message, which areas the project will have (for example backend, ui, infra, data), then re-run the scan with `--roles <their answer>`.

3. Ask the lead whether to accept the proposal as is, or what to change. Accept their edits (a path to add or remove, a branch to protect, a command to block). Re-run the scan with `--roles` if roles change; for other edits, apply first and then edit `.crew/roster.json` with the lead's changes.

4. Only after an explicit yes, apply:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/scan_repo.py" --project "$PWD" --apply $ARGUMENTS
   ```

   If a roster already exists the script refuses. Show the lead the message and ask before adding `--force`.

5. Tell the lead what was written and what each file is for:
   - `.crew/roster.json`: the team and the gates. The guard reads this before every tool call.
   - `.claude/agents/crew-*.md`: one agent per role. The block between the `crew:managed` markers is regenerated on re-scan; everything else is theirs to edit.
   - `.crew/team.html`: the team chart, for sharing.
   - `.crew/deny-rules.json`: permission deny rules for the second layer. Plugins cannot write settings, so ask the lead to merge it into `.claude/settings.json` (committed) or `.claude/settings.local.json` (private), and offer to show the exact JSON to paste.

6. Suggest running `/skeleton-crew:doctor` to confirm the setup.

Do not invent paths, commands or stacks that the scan did not report. If the lead asks for something the scan cannot see, add it to the roster by hand and say that it is unverified.
