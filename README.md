# Skeleton Crew

**An agent team for Claude Code whose rules are enforced, derived from your repository.**

Claude Code can run several agents on one request, as subagents or as an agent team. What it leaves to you, and to the agents' good behaviour, is everything that keeps such a team honest: who may edit what, whether work starts before you agreed to the plan, whether two agents are in the same file, and whether "done" means anything. Skeleton Crew makes each of those a check that runs before the tool call, not an instruction the agent may or may not follow.

It does two things.

**It derives the team and its limits from the repository.** A scan proposes the roles and the gates with the evidence for each line, and a hook enforces them:

- each builder may edit only the paths its role owns;
- builders may add tests but not change the ones already there;
- the tester edits tests only, and the reviewer edits nothing;
- nobody merges, pushes to a protected branch, runs your deploy commands or reads your secrets.

**It runs a request with that team.** `/skeleton-crew:run` plans the request into tasks and hands them out, and the same hook holds the process:

- no crew member changes a file until you have approved the plan;
- taking a task claims its files, and an edit to a file another member holds is denied;
- a task is done when the role's check commands pass, run by the plugin, not when the member says so;
- a review closes only on the reviewer's verdict, and the reviewer cannot edit;
- every run leaves a report: the check output, the review rounds, and every call the hook denied.

The limits are enforced in two places. Everything Claude Code's own permission rules can express is written as deny rules. A hook that runs before each tool call covers what a rule cannot: which agent is acting, which branch you are on, what the run's plan and claims say, and spellings a prefix rule does not match. [How strong the enforcement is](#how-strong-the-enforcement-is) says where that stops: rules on the file tools are exact, rules on shell commands are best effort.

> Status: 0.3.0, pre-release. Runs are tested on Claude Code 2.1.332 with subagents and with in-process agent-team teammates. Skeleton Crew builds on Claude Code's agent teams, permissions, auto mode and sandbox; it replaces none of them.

## Install

```bash
claude plugin marketplace add https://github.com/VENKATAASHOK/skeleton-crew
claude plugin install skeleton-crew@skeleton-crew
```

Or for one session from a clone: `claude --plugin-dir /path/to/skeleton-crew`.

Requirements: Claude Code 2.1 or later, Python 3.9 or later on `PATH` as `python3`. Standard library only, nothing to install. Developed and tested on macOS and Linux.

## Derive the policy: `/skeleton-crew:init`

The scan is static Python with no model calls, so it is fast and gives the same answer every time. It reads manifests, CI config, scripts and imports, and proposes:

**Gates, for every session and every subagent**

- **Protected branches**, from your default branch and from CI config that deploys on push (GitHub Actions, Bitbucket Pipelines, GitLab CI).
- **Blocked commands**, from what your own scripts and pipelines run: `pulumi up`, `terraform apply`, `kubectl apply`, `docker push`, `flyway migrate`, `npm publish` and so on.
- **Blocked entry points**: the shell scripts, `make` targets and package scripts that run those commands, such as `scripts/deploy.sh` or `make deploy`.
- **Deny-read paths** for `.env` files, keys, certificates and config with encrypted secrets. Committed examples such as `.env.example` stay readable.

**Roles, for `crew-*` agents**

- **Builders by area.** A `package.json` with React makes a `ui` role owning that directory, a `pyproject.toml` with FastAPI makes `backend`, `Pulumi.yaml` or `*.tf` makes `infra`, migrations and dbt make `data`, `CMakeLists.txt` makes `native`. Nested areas are carved out so no two roles overlap. Each role lists the check commands found for its paths.
- **A tester** that may edit only test paths, and **a reviewer** that edits nothing.

Every line carries its evidence. Nothing is written until you accept. Then it writes:

```
.crew/roster.json            the policy; the hook reads this
.crew/deny-rules.json        the same policy as Claude Code permission deny rules
.crew/policy.html            the policy on one page, for sharing
.crew/repo-map.json          everything the scan found
.claude/agents/crew-*.md     one agent per role
```

and, if you choose, merges the deny rules into `.claude/settings.json` (shared) or `.claude/settings.local.json` (this machine). The merge only adds rules.

Agent files have a managed block that re-scans regenerate. Everything outside it is yours to edit. Re-running `init` on a repo with a roster refuses to overwrite unless you say so. Add `--verify` to run each detected check command and mark it verified or failed before you decide.

In a repository that is a single package there is one builder that owns everything, so path ownership has nothing to divide. You still get the gates, test integrity and the tester and reviewer limits, and you can split areas by hand with `--roles`.

## Use the roles on their own

You do not need a run to use the roles. The generated agents are ordinary Claude Code agent definitions. Use them as subagents ("use the crew-backend agent to add the endpoint") or name them when spawning [agent-team](https://code.claude.com/docs/en/agent-teams) teammates ("spawn a teammate using the crew-ui agent type"). Agent teams leave it to you to keep teammates out of each other's files; the roles are that partition. They are enforced for subagents and for in-process teammates: see [Checking that role rules reach your agents](#checking-that-role-rules-reach-your-agents).

Role rules apply to work done by a `crew-*` agent. Your main session is the lead: it gets the gates but not the role rules.

## Run a request with the crew: `/skeleton-crew:run`

```
/skeleton-crew:run add a health endpoint and show its status in the UI
```

The lead (your session) restates the request, writes a brief and a task plan, and shows you the plan. Each task has one role, the files it will change, and what done means. Then the crew agents do the work, as agent-team teammates when [agent teams](https://code.claude.com/docs/en/agent-teams) are switched on and as subagents otherwise. These hold whatever the agents say, because the hook and the board enforce them:

| Step | What is enforced |
| --- | --- |
| Plan approval | Until you approve the plan, every crew member's edit is denied. Agents cannot run `approve`. |
| File claims | Taking a task claims its files. An edit to a file another member holds is denied, naming the holder. Ownership still applies outside the claims. |
| Done | `task done` runs the role's check commands. If one fails or times out, the task stays open. A role with no checks is recorded as done but unverified. |
| Stopping | A member that stops, or a teammate that goes idle, while it still holds a task is sent back once to finish or release it. If it stops again, the task and its files are freed for another member. |
| Team size | No more members hold tasks at once than `team.max_members` in the roster. |
| Review | A review task closes only with the reviewer's verdict. `changes` reopens it, and it cannot be taken again until every task added since is done. The reviewer cannot edit. |

A member seen for the first time in a run is told the state of the run and the open tasks for its role.

**Teammates or subagents.** `team.mode` in the roster decides: `team`, `delegate` (subagents), or `auto`, which picks `team` when `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS` is on. In team mode the lead spawns one teammate per role, using the role's `crew-*` agent type, and sends it tasks by message. A headless (`-p`) session has no teammates and uses subagents whatever the mode says. The enforcement is the same in both.

**Permission prompts.** Members call the board through the shell, so in a session that asks before shell commands you are asked for each board command. To skip that, allow it in `.claude/settings.json`: `"permissions": {"allow": ["Bash(.crew/crew *)"]}`. The hook still decides who may run which board command.

The run is recorded in `.crew/runs/<id>/run.json`: brief, tasks, who held what, and the output of every check. Only the board command (`.crew/crew`, written when a run starts) changes it; the hook denies editing those files, for the lead's session too. Denials are in `.crew/guard.log`.

**The report.** Closing a run writes `.crew/runs/<id>/report.html`, a single page with no outside resources: each task with its check output, tasks that were done without any check, the review rounds, what each member edited, every call the hook denied during the run, uncommitted changes, and the timeline. `.crew/crew report` writes it for an open run.

Limits, stated plainly:

- The lead is a model following a playbook. It is told to ask you before approving; the hook stops crew agents from approving but cannot tell whether you said yes.
- The board learns who is calling from the hook. A crew command hidden inside a script, or built with variables, is refused rather than trusted.
- A member may still edit an unclaimed file inside its own role's paths.
- A run can be closed without an approving review, or with tasks open. The board does not stop that; the report says so at the top.
- In the report, a member's edits are those made with the file tools. Files written by a shell command are not attributed to a member, and the list of uncommitted changes can include work from before the run. Denials are matched to the run by time, so they include calls from the lead's session.
- Team mode is tested with Claude Code 2.1.332 and in-process teammates. Split-pane teammates are untested.
- A teammate's role comes from Claude Code's team config, which is not a documented interface. If the hook cannot find a teammate there while a run is open, that teammate cannot change files (`unidentified`) until it can; switch the roster to `"mode": "delegate"` if that happens. Outside a run, such a teammate gets the gates without the role rules, as before.
- A teammate whose task was freed on its second idle is not told; the board's "Recent" lines say so, and its next `task done` is refused until it claims the task again.
- The run does not use Claude Code's built-in task list, and no hook checks it. In the tested sessions the lead had no task list tool, so mirroring is not built.
- The start, stop and idle hooks are a convenience and fail open: if one errors, the member starts or stops as usual and the error is logged. A claim left behind is freed by the lead with `task release`.

## Without any setup

With the plugin installed and no roster, every session and every subagent is still denied:

| Attempt | Result |
| --- | --- |
| `git push origin main`, `git push` while on `main` or `master` | denied: protected branch |
| any force push: `--force`, `-f`, `--force-with-lease`, `--mirror`, `+refspec` | denied: no force push |
| `git merge` while on a protected branch, `gh pr merge`, `glab mr merge`, merge API calls | denied: agents do not merge |
| `git commit --no-verify` | denied: skips your own hooks |
| `rm -rf /`, `rm -rf ~` | denied |

Each denial comes back to the model as one line naming the rule and what to do instead. Denials are logged to `.crew/guard.log` once a `.crew/` folder exists.

## What the hook enforces

| Rule | Who | Denied when |
| --- | --- | --- |
| Protected branches | everyone | push to, merge into, hard reset, delete or force-move a protected branch, including with `git update-ref` |
| No force push | everyone | any force variant |
| No merge | everyone | merging a pull request by CLI, API call or MCP tool |
| Commit and push policy | everyone | `agents_may_commit` or `agents_may_push` is false in the roster; `--no-verify` |
| Blocked commands | everyone | a command matches `blocked_commands`, or runs a file in `blocked_scripts` |
| Deny read | everyone | the path matches `deny_read`, through Read, Grep, an edit tool or a shell command |
| Human-only config | any subagent | changing `.crew/roster.json` or `.claude/settings*.json` |
| Run state | everyone | changing anything under `.crew/runs/` other than through the board command |
| Lead only | any agent | running the board's `start`, `brief`, `plan`, `approve`, `close` or `task add` |
| Ownership | builders | changing a path the role does not own |
| Tests only | tester | changing a path outside `test_paths` |
| Read only | reviewer | any change to files, the index or history |
| Test integrity | builders | changing or removing a test that exists on the base branch |
| Plan gate | crew members | changing a project file while the open run's plan is not approved |
| Claims | crew members | changing a path another member holds in the open run |
| Unidentified | teammates | changing a file during a run when the hook cannot find the teammate's role |

The rules for everyone, for any subagent and for any agent are safety rules: if the hook hits an internal error while checking them, the call is denied. The rest are role rules: an error there allows the call and logs it, so a bug in this plugin never stops you working.

## How strong the enforcement is

Be clear about this before you rely on it.

- **File tools are exact.** Edit, Write, MultiEdit, NotebookEdit and Read name their path, and the hook resolves it, following symlinks. An out-of-ownership edit through these tools does not get through.
- **The shell is best effort.** The hook parses each command rather than matching text. It follows `bash -c`, `eval`, `$(...)`, subshells, heredocs fed to a shell, wrappers such as `env`, `sudo` and `timeout`, `git -C` and `git -c`, `cd`, redirects, and write commands such as `sed -i`, `cp`, `mv`, `tee` and `git checkout -- path`. It reads a patch before `git apply`, `git am` or `patch` runs and judges the files it changes; a crew agent may not apply a patch the hook cannot read, such as one piped in. A git command whose name is held in a variable (`$GIT push origin main`) is judged as git. It cannot see what is decided at run time: a subcommand or path held in a variable, a script in another language that works out its own paths, or a recursive tool such as `grep -r` or `tar` reading a secret it was not pointed at.
- **Native deny rules are the same kind of thing.** Claude Code documents that a Bash deny rule stops the usual spelling of a command and not, for example, `git -C . push`. The hook covers many of those spellings; neither is a security boundary around a program.
- **For a boundary, use the sandbox.** Claude Code's sandbox limits the filesystem and network at the OS level, whatever the command text says. With it on, Claude Code applies the `Read` deny rules from your settings to every shell command, which closes the `grep -r` and `tar` gap for secrets. Skeleton Crew is the policy layer on top, and it knows things the sandbox does not: roles, branches and which tests are established.

`/skeleton-crew:doctor` reports whether the deny rules are in a settings file, whether the sandbox is on, whether an allow rule pre-approves something the policy blocks, and which paths no role owns.

Every spelling the hook is known to catch, and the ones it is known to miss, are listed in [tests/test_bypass_matrix.py](tests/test_bypass_matrix.py).

### Checking that role rules reach your agents

The hook recognises a role by the `agent_type` Claude Code passes to hooks: the `name` in the agent file. This is verified for subagents. An agent-team teammate is different: Claude Code passes the name the lead gave it (`api-dev`) as `agent_type`, not the agent type it was spawned with (`crew-backend`). For a teammate the hook therefore reads the agent type from the team config Claude Code keeps for the session (`teams/session-<id>/config.json` in the Claude config directory) and remembers it for the teammate's life. Tested with Claude Code 2.1.332 and in-process teammates. Split-pane teammates are untested, and that config file is not a documented interface: if Claude Code changes it, a teammate falls back to the gates without the role rules, and during a crew run it cannot change files at all. To see what your own setup passes, add `"trace": true` to `.crew/roster.json`, have a `crew-*` agent make one edit, and read `.crew/guard.log`. Each line shows the `agent_type` received and the role it mapped to. An agent the hook does not recognise gets the gates but not the role rules.

## Roster reference

```json
{
  "protected_branches": ["main", "release/*"],
  "pr_base": "main",
  "agents_may_commit": true,
  "agents_may_push": true,
  "builders_may_edit_tests": false,
  "blocked_commands": ["\\bpulumi\\s+(up|destroy)\\b"],
  "blocked_scripts": ["scripts/deploy.sh"],
  "deny_read": ["**/.env", "**/*.pem"],
  "test_paths": ["**/tests/**", "**/*.test.*"],
  "roles": {
    "backend": { "agent": "crew-backend", "owns": ["api/**"], "checks": ["cd api && python -m pytest -q"], "skills": ["skeleton-crew:stack-fastapi"] },
    "tester": { "agent": "crew-tester" },
    "reviewer": { "agent": "crew-reviewer" }
  },
  "cross_review": ["shared/client.ts"],
  "team": { "mode": "auto", "max_members": 4, "check_timeout": 300 }
}
```

- Path globs are gitignore-style: `**` crosses directories, a pattern without a slash matches a file name anywhere. Branch patterns match the whole branch name, so `main` does not match `feature/main`.
- `blocked_commands` are regular expressions tested against each command that would run, starting at the command name. `pulumi --stack prod up` matches `\bpulumi\s+up\b`; a commit message that mentions `pulumi up` does not.
- `pr_base` is the branch test integrity compares against. A test the builder added on the current branch stays editable.
- Two builder roles may not own overlapping paths; the roster is rejected if they do.
- `cross_review` lists files imported from more than one area. They are named in the agent files and not enforced.
- `team` is for `/skeleton-crew:run`: `mode` (`auto`, `team` or `delegate`), `max_members` (members holding tasks at once) and `check_timeout` (seconds each check command may run in `task done`).
- A role may carry `"model"` (`sonnet`, `opus`, `haiku`, `inherit` or a full model name). `init` writes it into the agent file's frontmatter.
- The roster never holds credentials.

## Stack skills

Builders preload a short skill for each stack found in their paths: what not to run, how to test, what to say in the report. Shipped: `pulumi`, `terraform`, `react-typescript`, `fastapi`, `go`, `cmake-cpp`, `sql-migrations`. Adding one is a two-file pull request; see [CONTRIBUTING.md](CONTRIBUTING.md).

## What it does not do

- Start agents by its own means, run agents other than Claude Code, or provide a panel. `/skeleton-crew:run` works through Claude Code's own subagents and agent teams, from your session, and its record is the terminal and the HTML report.
- Decide for you. The lead asks before the plan is approved; the hook cannot tell whether you said yes, only that no crew agent approved it.
- Deploy anything, approve anything, or merge anything. Ever.
- Replace Claude Code's permissions, auto mode or sandbox. It sits on top of them.
- Apply role rules, the plan gate or claims to your main session, or to agents it did not generate. The lead is trusted to follow the playbook; the crew members are checked.
- Run outside Claude Code.

## Development

```bash
python3 tests/run_tests.py -v
claude plugin validate . --strict
```

MIT. See [LICENSE](LICENSE).
