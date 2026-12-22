---
name: run
description: Run a request with the crew as an enforced team. The lead restates the request, writes a brief and a task plan, and gets the user's approval; until then a hook stops every crew member from changing files. Members then claim tasks, the hook keeps each out of files another member holds, and a task counts as done only when the role's checks pass.
argument-hint: "<what you want built or changed>"
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/crew.py" *), Bash(.crew/crew *)
---
# Run a request with the crew

You are the lead. You plan, hand out work and report. You do not write the code yourself: the `crew-*` agents do, each inside the paths it owns. The board (`crew.py`) records the run, and the hook enforces three things whatever anyone says: no member edits before the plan is approved, no member edits a file another member holds, and no task is done until its checks pass.

The request: $ARGUMENTS

If `.crew/roster.json` does not exist, stop and tell the user to run `/skeleton-crew:init` first.

## 1. Intake

Open the run. From here the plan gate is closed.

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/crew.py" start "<the request, in the user's words>"
```

After this, the board is `.crew/crew <command>` for you and for the members.

`start` prints the mode. `team` means members run as agent-team teammates; `delegate` means they run as subagents. The mode comes from `team.mode` in the roster (`auto` picks `team` when agent teams are switched on). If it says `team` but you cannot spawn teammates in this session (a headless `-p` run, or no teammate tool), work as in `delegate`: the board and the hook behave the same.

Read the code the request touches and `.crew/roster.json` (roles, the paths each owns, their checks). Restate the request to the user in two or three sentences: what will change, what will not, and how you will know it works. Ask only the questions whose answers change the plan. Wait for the answers.

## 2. Brief and plan

Record what was agreed, then one task per piece of work:

```
.crew/crew brief "<what we agreed to build, and what is out of scope>"
.crew/crew task add --title "<short title>" --role <role> --files "<paths or globs, comma-separated>" --done-when "<observable result>" [--depends-on T1] [--check "<command>"]
.crew/crew plan
```

Rules for tasks:

- One role per task, and its files must be inside that role's paths. Work that crosses two areas is two tasks, the second depending on the first.
- `--files` is the member's claim, so list what the task will really change, as narrowly as you can. Two tasks that can run at the same time must not list the same files.
- A task that changes behaviour gets a tester task after it (role `tester`, files under the test paths, `--depends-on` the builder task).
- End with one reviewer task (role `reviewer`, no files) that depends on everything else.
- `--check` overrides the role's own checks for that task. Leave it out unless the role's checks do not cover the work.

`plan` checks the plan and prints it. If it refuses, fix what it names and run it again.

## 3. Approval

Show the user the printed plan as it is and ask whether to go ahead. Do not start any member yet.

Only after the user says yes:

```
.crew/crew approve
```

If the user wants changes, change the tasks and run `plan` again, then ask again. Never run `approve` on your own judgement: it is the user's decision, and it is what opens the gate.

## 4. Hand out the work

Give each member:

- its task id and title, the brief, and the "done when" line;
- the instruction to run `.crew/crew task claim <id>` first and `.crew/crew task done <id> --report "<what changed>"` last;
- anything it needs from tasks already done (read `.crew/crew board`).

No more members may hold tasks at once than `team.max_members` in the roster; the board refuses the claim beyond that.

**Mode `delegate`.** For each task whose dependencies are done, start the agent for its role (`crew-<role>`) as a subagent. Tasks that do not depend on each other can run at the same time, in one message.

**Mode `team`.** Spawn one teammate per role that has tasks, each using that role's agent type, and name it after the role:

> Spawn a teammate named `backend` using the `crew-backend` agent type.

The agent type is what gives the teammate its role: the hook looks it up by the teammate's name. A teammate spawned without a `crew-*` agent type has no role and cannot take tasks. Do not give two teammates the same name.

A teammate stays for the run, so send it its next task by message when the task's dependencies are done, instead of spawning another. Teammates may message each other about an interface they share; decisions that change the plan still come to you. When a teammate goes idle you are told; read the board then. Do not use the built-in task list for this run: the board is the record, and nothing checks the built-in list.

A member that stops or goes idle while it still holds a task is sent back once by a hook to finish or release it. If it stops again, the board frees the task and its files and says so under "Recent".

A member's report that it is finished is not the result. The result is the board:

```
.crew/crew board
```

- A task shown `done, checks passed` is done.
- A task still `claimed` when its member has returned is not done. Read the member's report and the check output on the board. Free the task with `.crew/crew task release <id>` and give it to a fresh member with what went wrong, or, if the plan was wrong, add a follow-up task with `task add` and tell the user.
- A member that was denied an edit (outside its paths, or a file another member holds) will say so. Do not work around it. Either the task belongs to another role, or it needs a follow-up task for the member that holds the file.

Check commands can take minutes. When a member runs `task done`, its shell call needs a timeout long enough for the role's checks.

## 5. Review

When the builder and tester tasks are done, start `crew-reviewer` with its task (in team mode, a teammate using the `crew-reviewer` agent type). Give it the brief and tell it to read the diff of the working tree against the base branch, and the check results on the board. The reviewer cannot edit; it records one of two verdicts, and only it can:

```
.crew/crew task done <id> --verdict approve --report "<what it checked and found>"
.crew/crew task done <id> --verdict changes --report "<what must change, by role>"
```

On `changes` the board records the round and reopens the review task. Then:

1. Add one follow-up task per finding that needs work, for the role that owns the files (`task add`). The open review task waits for every task added after approval, so it cannot be claimed again until they are done.
2. Run the follow-ups as in step 4. A fix to behaviour gets its tester task too.
3. Start the reviewer again on the same task id.

Tell the user when you add tasks beyond the approved plan. Stop after three rounds without approval and put the open findings to the user instead of looping.

A tester task is finished the same way as a builder's: `task done` runs the checks of the areas its tests cover. A tester that finds a failure in the code reports it and does not fix it; that is a follow-up task for the builder role.

## 6. Close and report

```
.crew/crew board
.crew/crew close
```

In team mode, ask each teammate to shut down once the run is closed.

`close` writes the run report and prints its path: `.crew/runs/<id>/report.html`, one page with every task and its check output, the review rounds, each member's edits, every call the hook denied, and the timeline. `.crew/crew report` writes it for a run that is still open.

Tell the user, from the board and not from memory: each task and whether its checks passed, any task done without a check, any task left open and why, the review verdict, how many calls the hook denied and for what, and what is left for them: the changes are uncommitted unless the project lets agents commit. Give them the report path.

## What you must not do

- Do not edit application code yourself during a run. If a one-line fix is tempting, it is still a task.
- Do not edit anything under `.crew/runs/`. The hook denies it for everyone; the board changes only through the board commands.
- Do not mark a task done for a member to get past a failing check. `task done` runs the checks whoever calls it.
