# Skeleton Crew as a coordinator: an enforced team on native agent teams

Plan written 2026-12-21. Status: approved in direction; M0 done (results below), M1 not started. This file is self-contained so a new
session can pick it up without the earlier conversation.

## Handoff: state of the repository

- Branch `feature/skeleton-crew-enforced-roles`. Last pushed commit `240f810` (the repositioning to enforced roles).
- **Uncommitted on that branch** (the owner commits; see rules below): patch checks for `git apply` / `git am` /
  `patch`, `git update-ref` and `git symbolic-ref` on protected branches, hidden command names (`$GIT push`),
  the doctor sandbox check, and `tests/test_bypass_matrix.py`. Files: `scripts/guard.py`, `scripts/shellparse.py`,
  `scripts/doctor.py`, `tests/test_doctor.py`, `tests/test_bypass_matrix.py`, `README.md`, `CHANGELOG.md`,
  `skills/doctor/SKILL.md`, and this file.
- Tests: `python3 tests/run_tests.py -v` (93 passing on Python 3.13 and 3.9; 3.9 via `uv run --python 3.9 python tests/run_tests.py`).
  Plugin check: `claude plugin validate . --strict`.
- Teammate identity is now verified (M0 results below): a teammate's `agent_type` in hooks is its **name**, not its
  agent type, so role rules do not reach teammates today. Subagents are unaffected.
- The scratch test repository used for live runs was in a temp folder and is gone. Rebuild it from
  `tests/fixtures/web-api` (git init, feature branch, `scan_repo.py --apply`, add `"trace": true` to the roster).

## Working rules for this repository

- Never run `git commit` or `git push`, and never open pull requests. Leave changes uncommitted and summarise what
  changed and how it was tested. Branches are named `feature/skeleton-crew-<slug>`.
- Python 3.9+, standard library only. Safety rules in the hook fail closed; role rules fail open.
- Do not claim more than is enforced. File-tool rules are exact; shell rules are best effort, and the README says so.
- Keep private repository names out of fixtures, docs and web requests.

## Decisions already made

1. Runtime: Claude Code's native agent teams, with subagents as the fallback. No own launcher.
2. Agents: Claude Code only for now.
3. Interface: terminal plus a generated HTML report. No panel.
4. File boundaries: static ownership as the outer wall, enforced claims inside it.

## Reference: the product to beat

Ensemble (`DueGin/orca-ensemble`, v0.5.30, an Orca plugin). Team, delegation and swarm modes; lead intake, task
board, plan approval, team board, review round, run report; members on Claude, Codex, Gemini and others. Its file
claims are a registry (`agent-team claim` refuses an overlapping claim, but nothing stops an unclaimed edit), and
terminal members run with `--dangerously-skip-permissions`. It has no branch, merge, deploy or secret gates.

## Context

Decided 2026-12-21: Skeleton Crew should coordinate a team as well as restrict it, and be a better product than the
Orca plugin Ensemble. Choices made: run on Claude Code's native agent teams, Claude Code only, terminal plus a
generated HTML report.

Ensemble's weak points are the target: its file claims are a record nobody enforces, members run with full access,
the team file is written by hand, and "done" is whatever the member says. Skeleton Crew already has the enforcement
(hook, deny rules, repo scan). This plan adds the coordination on top, so each coordination step is backed by a check:

| Step | Ensemble | Skeleton Crew after this plan |
| --- | --- | --- |
| Team definition | hand-written `.team.json` | derived by the scan, editable |
| Plan approval | lead waits for you | no crew builder can write until the plan is approved (hook) |
| File claims | advisory board | hook denies edits to a path another member holds |
| Done | member's word | role's check commands pass, run by the plugin |
| Review | peer round | reviewer that cannot edit, tester that edits tests only |
| Record | run report tab in Orca | `.crew/runs/<id>/report.html`, includes every denial |

What the docs confirm we can build on: `TaskCreated`, `TaskCompleted` and `TeammateIdle` hooks can block with
feedback; `SubagentStart` fires each time an in-process teammate handles a message and carries `agent_id` and
`agent_type`; the team config records each teammate's agent type; teammates are not spawned in `-p` mode (a named
subagent runs as an ordinary subagent there).

## Design

**One board, two ways to run it.** The source of truth is our own run state, not the native task list, because we
need fields it does not have (role, files, check results) and a record that outlives the session.

```
.crew/runs/<id>/run.json     brief, state, tasks, claims, members, check results
.crew/runs/<id>/report.html  generated
.crew/runs/current           id of the open run
```

- **`scripts/crew.py`** (new, stdlib): the only writer of run state. Subcommands `start`, `brief`, `plan`, `approve`,
  `task claim|done|release|add`, `claim`, `board`, `post`, `close`, `report`. Agents call it through Bash; file-locked
  writes. Crew agents are denied direct edits to `.crew/runs/**` (extend `scratch()` / `HUMAN_ONLY` handling in
  `scripts/guard.py`), so the board cannot be forged with an editor.
- **`skills/run/SKILL.md`** (new, `/skeleton-crew:run <request>`): the lead's playbook. Intake (restate, ask),
  brief, task plan (each task: role, files, depends-on, done-when), show it to the user, `approve` only on the
  user's yes, hand out work, wait, review round, summarise, generate the report.
- **Mode `team`** (interactive): the lead spawns teammates "using the crew-<role> agent type" and mirrors tasks into
  the native task list so the built-in task view works.
- **Mode `delegate`**: the lead uses `crew-*` subagents. Chosen automatically when agent teams are off or the session
  is headless. This is also what makes the whole flow testable with `claude -p`.
- No swarm mode, no own launcher, no panel.

**Enforcement added to the hook (`scripts/guard.py`, role rules section):**

1. **Plan gate.** While the current run's state is `intake` or `planned`, a crew builder's write is denied with
   "the plan is not approved yet". `approve` is refused when the caller is a crew agent (hook sees `agent_type`).
2. **Enforced claims.** `judge_write()` gains a claims check: a path held by another member is denied, naming the
   holder. A task's `files` are claimed for its owner when it takes the task and released on `done`, on
   `TeammateIdle`, and on `close`. Ownership stays the outer wall; claims divide work inside a role and in
   single-package repos. Reuse `crewlib.any_match()` and `relative_to_project()`.
3. **Verified done.** `crew.py task done T1` runs the owning role's `checks` from the roster (already detected by
   `scan_repo.py`, with `--verify` logic to reuse) with a timeout, stores output, and refuses on failure. A
   `TaskCompleted` hook is the backstop in team mode: it blocks native completion while the board task is unverified.
4. **Identity.** Members are keyed by `agent_id`. Role comes from `agent_type` for subagents and from the team
   config's `agentType` (looked up by teammate name) for teammates; see M0. The first resolution is cached as
   `agent_id → role, name` in run state. `TeammateIdle` releases that member's claims and, if it still holds a task
   without a report, sends it back once.

**Team definition.** `scan_repo.py` adds a `team` block to the roster proposal (`mode: auto`, `max_members`, lead
notes) and optional `model` per role, written into the generated agent files' frontmatter. `crewlib.validate_roster()`
learns the new keys. No separate team file: the roster is the team file.

**Report.** `scripts/report.py` (new) renders run state plus the run's lines from `.crew/guard.log`: brief, task
board with check results, claims timeline, denials, files changed per member. Follows `render_html()` in
`scan_repo.py` for style.

**Hooks file.** `hooks/hooks.json` gains `SubagentStart`, `TeammateIdle`, `TaskCompleted` entries calling a new
`scripts/events.py`; the existing `PreToolUse` entries are unchanged. Event hooks fail open and log.

## Milestones

**M0. Teammate identity. Done 2026-12-21** (Claude Code 2.1.332, in-process teammates, two live runs in a scratch
repo built from `tests/fixtures/web-api`; `tmux` is not installed, so the session was driven through a Python `pty`).

- In `PreToolUse`, `SubagentStart`, `SubagentStop` and `TeammateIdle`, a teammate's `agent_type` is the **teammate
  name** the lead chose (`api-dev`), not the agent type it was spawned with (`crew-backend`). `agent_id` is
  `a<name>-<16 hex>` and is stable for the teammate's life. `TeammateIdle` also carries `teammate_name` and `team_name`.
- Consequence today: `agent_role()` returns no role for a teammate, so it gets the gates but not the role rules. In
  the run, a `crew-backend` teammate edited `ui/src/App.tsx` with no denial. The README now says teammates are
  not covered until the fix ships.
- The real type is in the team config: `<config dir>/teams/session-<first 8 of session_id>/config.json`, where
  `members[]` has `name`, `agentId` (`<name>@<team>`), `agentType` (`crew-backend`) and `backendType`. `<config dir>`
  is `$CLAUDE_CONFIG_DIR` or `~/.claude`. The member entry is written before the teammate's first tool call and removed
  when the teammate shuts down.
- `SubagentStart` fires on every message a teammate handles, with the name as `agent_type`, so it cannot supply the
  role on its own.
- `TaskCreated` / `TaskCompleted` did not fire: that session had no shared task list tool, and the lead said so. The
  `TaskCompleted` backstop in the design is unproven; do not build on it until it is seen firing.
- Not tested: split-pane teammates (no `tmux` here).

Decision from this: resolve role as `agent_type` → roster role, else `agent_type` as teammate name → team config
`agentType` → roster role. Key members and claims on `agent_id`. Cache `agent_id → role` in run state on first
sight so a later config removal does not drop the role. If the config cannot be read, an unknown agent in a session
that has a team directory should be logged, and the open question is whether role rules then fail open (as now) or
writes are denied; settle that in M2.

**M1a. Teammate role lookup (first change on the coordinator branch, ships in 0.3.0).** `agent_role()` falls back
to the team config as decided in M0, with tests fed a recorded config, and the README limitation is removed.

**M1. Board and delegate mode.** `crew.py`, run state, `skills/run`, plan gate, enforced claims, verified done, with
subagents. Fully testable headless.

**M2. Team mode.** Teammate spawning in the playbook, `events.py` hooks, native task mirroring, idle handling.

**M3. Report and review round.** `report.py`, reviewer and tester steps in the playbook, denials in the report.

**M4. Positioning and release.** README rewritten around "an agent team whose rules are enforced"; remove
"does not coordinate" lines from README, `plugin.json`, `marketplace.json`, agent templates; CHANGELOG; version
0.3.0 (the uncommitted enforcement work ships as 0.2.0 first).

## Before starting

The step 2 enforcement work (patch checks, `update-ref`, bypass matrix, doctor sandbox check) is uncommitted on
`feature/skeleton-crew-enforced-roles`. Commit it yourself first; this work then goes on a new branch
`feature/skeleton-crew-coordinator`, left uncommitted for your review as usual.

## Critical files

- New: `scripts/crew.py`, `scripts/events.py`, `scripts/report.py`, `skills/run/SKILL.md`,
  `tests/test_crew.py`, `tests/test_events.py`, `tests/test_report.py`
- Changed: `scripts/guard.py` (plan gate, claims in `judge_write()`, run-state write protection),
  `scripts/crewlib.py` (run-state load, roster keys), `scripts/scan_repo.py` (team block, model per role),
  `hooks/hooks.json`, `templates/agents/*.md` (how to use `crew.py`), `tests/test_manifests.py`, `README.md`

## Verification

- Unit tests for the board state machine, claim overlap, plan gate, done-with-failing-check, event handlers fed
  recorded hook JSON. Suite on Python 3.9 and 3.13; `claude plugin validate . --strict`.
- Headless end to end (`claude -p`, delegate mode) in the scratch repo: a request touching `api/` and `ui/`; confirm
  a write before approval is denied, a cross-claim edit is denied, a task with a failing check stays open, and the
  report lists all three.
- Team mode end to end through `tmux`, or by you if that fails: two teammates, same checks, plus the trace log
  showing each teammate's identity.
- Guard latency stays under about 50 ms with a run open.

## Risks

- Agent teams are experimental; hook fields for teammates may change. Delegate mode is the fallback and M1 does not
  depend on teams at all.
- Split-pane teammates are untested (M0 covered in-process only). Until tested, team mode is documented as in-process only.
- The team config path and its `agentType` field are not a documented interface. The lookup is isolated in one
  function, logged when it misses, and covered by a recorded-config test.
- Check commands can be slow. `done` gets a per-role timeout and reports a timeout as "unverified", not as passed.
- The lead is a model following a playbook. The gates above are what hold when it does not.
