---
name: init
description: Scan this repository and derive its agent policy with evidence - protected branches, blocked deploy commands and scripts, secret paths, and which role may edit which paths. Proposes first; writes the roster, the permission deny rules and the role agents only after the lead accepts.
argument-hint: "[--verify] [--roles backend,ui]"
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/scan_repo.py" *)
---
# Derive the agent policy for this repository

You are helping the lead adopt Skeleton Crew here. Propose, let them decide, then apply. Never write before they accept.

1. Run the scan and show the proposal as it comes out, without summarising it away:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/scan_repo.py" --project "$PWD" $ARGUMENTS
   ```

   If the lead passed `--verify`, the check commands are executed and marked verified or failed. Mention failed ones explicitly; a failed check is still proposed but the lead should know.

2. If the scan found no components, or says the repository is one package, the gates still apply in full but there is only one builder. Ask the lead, in one message, whether they want areas split by hand (for example backend, ui, infra, data). If yes, re-run the scan with `--roles <their answer>` and ask which paths each owns.

3. Ask the lead whether to accept the proposal as is, or what to change. Accept their edits (a path to add or remove, a branch to protect, a command to block). Re-run the scan with `--roles` if roles change; for other edits, apply first and then edit `.crew/roster.json` with the lead's changes.

4. Ask where the permission deny rules should go. They are what Claude Code enforces natively, in every permission mode:
   - `project`: `.claude/settings.json`, committed, so the whole team gets them. Recommend this.
   - `local`: `.claude/settings.local.json`, this machine only.
   - neither: they stay in `.crew/deny-rules.json` and only the hook enforces the policy.

5. Only after an explicit yes, apply. Add `--merge-settings project` or `--merge-settings local` if the lead chose one:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/scan_repo.py" --project "$PWD" --apply --merge-settings project $ARGUMENTS
   ```

   If a roster already exists the script refuses. Show the lead the message and ask before adding `--force`. The merge only adds rules; it never removes or reorders what is already in the settings file.

6. Tell the lead what was written and what each file is for:
   - `.crew/roster.json`: the policy. The hook reads it before every tool call.
   - `.crew/deny-rules.json` and the settings file: the same policy as Claude Code permission rules, for everything a rule can express.
   - `.claude/agents/crew-*.md`: one agent per role, usable as a subagent or as an agent-team teammate. The block between the `crew:managed` markers is regenerated on re-scan; everything else is theirs to edit.
   - `.crew/policy.html`: the policy on one page, for sharing.

7. Say plainly what is and is not enforced: file-tool rules are exact; shell rules are parsed, not executed, so they are best effort; role rules apply only to work done by a `crew-*` agent, not to the main session. Suggest running `/skeleton-crew:doctor` to confirm the setup.

Do not invent paths, commands or stacks that the scan did not report. If the lead asks for something the scan cannot see, add it to the roster by hand and say that it is unverified.
