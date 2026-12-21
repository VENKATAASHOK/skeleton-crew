# Changelog

## Unreleased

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
