# Changelog

## 0.3.0

Skeleton Crew coordinates a team as well as limiting it: a run with a plan, file claims, verified completion, a review round and a report, each step backed by the hook. This reverses the 0.2.0 decision to leave coordination out. Members run as agent-team teammates or as subagents.

### Added

- `/skeleton-crew:run <request>`: the lead plans a request into tasks, you approve the plan, and the crew agents do the work as agent-team teammates or as subagents.
- `scripts/crew.py`, the board, called as `.crew/crew`: `start`, `brief`, `task add|claim|done|release`, `plan`, `approve`, `claim`, `unclaim`, `post`, `board`, `close`. Run state lives in `.crew/runs/<id>/run.json`.
- Plan gate: while a run is not approved, a crew member's edit is denied (`plan-gate`). `start`, `brief`, `plan`, `approve`, `close` and `task add` are denied to agents (`lead-only`).
- Enforced claims: taking a task claims its files; an edit to a path another member holds is denied (`claimed`).
- Verified done: `task done` runs the role's checks and keeps the task open on a failure or a timeout.
- Run state is denied to file edits and shell writes for every caller, the lead's session included (`run-state`).
- Generated agent files explain the board commands. Re-run `init` to refresh them.
- Team mode: `team` in the roster (`mode`, `max_members`, `check_timeout`). `auto` runs members as teammates when agent teams are on. `max_members` is enforced when a task is claimed.
- `scripts/events.py` on `SubagentStart`, `SubagentStop` and `TeammateIdle`: a new member is told the run's state and its role's tasks; a member that stops or idles while holding a task is sent back once, then its task and files are freed.
- A teammate the hook cannot find in the team config cannot change files while a run is open (`unidentified`).
- Optional `model` per role, written into the agent file's frontmatter.
- Review round: `task done <id> --verdict approve|changes --report ...` for review tasks, reviewer only. `changes` records the round and reopens the review behind the follow-up tasks.
- Run report: `scripts/report.py` writes `.crew/runs/<id>/report.html` on `close` and on `crew report`: tasks with check output, review rounds, members' edits, denials, timeline.
- The hook logs each file-tool edit a crew member makes during a run (`EDIT` lines in `.crew/guard.log`), for the report.

### Fixed

- Role rules now reach agent-team teammates. A teammate's `agent_type` in hooks is its name, not its agent type, so it used to get the gates only. The hook now reads the agent type from the session's team config. Tested with Claude Code 2.1.332, in-process teammates.

## 0.2.0

Repositioned: Skeleton Crew is the policy layer for subagents and agent teams, not an agent team of its own. The planned request pipeline is dropped; Claude Code's agent teams do the coordinating.

### Changed

- The guard parses shell commands instead of matching their text. It follows `bash -c`, `eval`, `$(...)`, subshells, shell heredocs, wrappers (`env`, `sudo`, `timeout`, `xargs` and others), `git -C` / `git -c`, and `cd`. Pushes, merges, blocked commands and secret reads are caught in those spellings.
- Ownership, tests-only, reviewer read-only, test integrity and human-only config now apply to files a shell command writes: redirects, `sed -i`, `cp`, `mv`, `tee`, `touch`, `dd`, `git checkout -- path`, `git rm` and inline interpreter code that writes.
- `blocked_commands` patterns are tested against each command that would run, starting at the command name. Options between the words no longer hide a command (`pulumi --stack prod up`), and text that only mentions one (a commit message, a grep pattern) no longer triggers it. Patterns written to match in the middle of a command line need rewriting.
- Branch patterns match the whole branch name: `main` no longer matches `feature/main`.
- Test integrity compares with the base branch (`pr_base`), so a builder can keep editing a test it added.
- `git push -n` is a dry run, not `--no-verify`. `-n` counts as no-verify only for `git commit`.
- `init` output leads with the gates, then the roles. `.crew/team.html` is now `.crew/policy.html`.
- Permission deny rules cover every detected risk, protected branches and blocked scripts, use the documented path forms, and keep `.env.example` and other examples readable.
- A single-package repository gets a `builder` role rather than a guessed `backend`, and the proposal says what roles add there.

### Added

- `blocked_scripts` in the roster: shell scripts that run a blocked command are blocked by path, however they are invoked. The scan also blocks the `make` targets and package scripts that run one.
- `scan_repo.py --merge-settings project|local` adds the deny rules to a settings file without touching what is there.
- The guard runs on Grep and on MCP tools that merge pull requests.
- No-roster defaults block `rm -rf` of `/` or the home directory, and overriding `core.hooksPath`.
- `"trace": true` in the roster logs the `agent_type` and role of every call, to confirm role rules reach subagents and teammates.
- `doctor` reports paths no builder role owns.
- The reviewer is denied git commands that change the working tree, index or history.
- Patches are read before they are applied: `git apply`, `git am` and `patch` are judged by the files the patch changes. A crew agent may not apply a patch the guard cannot read, such as one piped in.
- `git update-ref` and `git symbolic-ref` on a protected branch are blocked.
- A git command whose name is held in a variable or substitution (`$GIT push origin main`) is judged as git.
- `doctor` reports whether the sandbox is on. With it on, Claude Code applies the `Read` deny rules to every shell command.
- `tests/test_bypass_matrix.py` lists every spelling the guard is known to catch and the ones it is known to miss.

### Fixed

- A generated roster no longer denies reading `.env.example`.
- The hook matcher no longer misses Grep.
- Sample data under `fixtures/` and `testdata/` is not treated as components or as evidence.
- The package manager is taken from the nearest lockfile above a package, so workspaces get `pnpm run` rather than `npm run`.

## 0.1.0

- Guard hook: protected branches, no merge, no force push, commit and push policy, blocked commands, deny-read, human-only config, ownership, tests-only, reviewer read-only, test integrity. Safety rules fail closed.
- `init` skill and `scan_repo.py`: proposes roles and gates from the repository with evidence, writes roster, agent files, chart and deny rules.
- `doctor` skill and `doctor.py`.
- Stack skills: pulumi, terraform, react-typescript, fastapi, go, cmake-cpp, sql-migrations.
