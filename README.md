# Skeleton Crew

**Enforced roles for Claude Code subagents and agent teams, derived from your repository.**

Claude Code lets you run several agents at once, but it leaves the boundaries between them to you: nothing stops the backend agent from editing the UI, or any agent from rewriting the test that was failing. Skeleton Crew scans the repository, works out the policy with the evidence for each line, and enforces it:

- each builder may edit only the paths its role owns;
- builders may add tests but not change the ones already there;
- the tester edits tests only, and the reviewer edits nothing;
- nobody merges, pushes to a protected branch, runs your deploy commands or reads your secrets.

The policy is enforced in two places. Everything Claude Code's own permission rules can express is written as deny rules. A hook that runs before each tool call covers what a rule cannot: which agent is acting, which branch you are on, and spellings a prefix rule does not match.

> Status: 0.1.0, pre-release. It complements agent teams, auto mode and the sandbox; it does not coordinate agents or replace any of them.

## Install

```bash
claude plugin marketplace add https://github.com/VENKATAASHOK/skeleton-crew
claude plugin install skeleton-crew@skeleton-crew
```

Or for one session from a clone: `claude --plugin-dir /path/to/skeleton-crew`.

Requirements: Claude Code 2.1 or later, Python 3.9 or later on `PATH` as `python3`. Standard library only, nothing to install.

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

## Use the roles

The generated agents are ordinary Claude Code agent definitions. Use them as subagents ("use the crew-backend agent to add the endpoint") or name them when spawning [agent-team](https://code.claude.com/docs/en/agent-teams) teammates ("spawn a teammate using the crew-ui agent type"). Agent teams leave it to you to keep teammates out of each other's files; the roles are that partition. They are enforced for subagents today and not yet for teammates: see [Checking that role rules reach your agents](#checking-that-role-rules-reach-your-agents).

Role rules apply to work done by a `crew-*` agent. Your main session is the lead: it gets the gates but not the role rules.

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
| Ownership | builders | changing a path the role does not own |
| Tests only | tester | changing a path outside `test_paths` |
| Read only | reviewer | any change to files, the index or history |
| Test integrity | builders | changing or removing a test that exists on the base branch |

The first seven are safety rules: if the hook hits an internal error while checking them, the call is denied. The last four are role rules: an error there allows the call and logs it, so a bug in this plugin never stops you working.

## How strong the enforcement is

Be clear about this before you rely on it.

- **File tools are exact.** Edit, Write, MultiEdit, NotebookEdit and Read name their path, and the hook resolves it, following symlinks. An out-of-ownership edit through these tools does not get through.
- **The shell is best effort.** The hook parses each command rather than matching text. It follows `bash -c`, `eval`, `$(...)`, subshells, heredocs fed to a shell, wrappers such as `env`, `sudo` and `timeout`, `git -C` and `git -c`, `cd`, redirects, and write commands such as `sed -i`, `cp`, `mv`, `tee` and `git checkout -- path`. It reads a patch before `git apply`, `git am` or `patch` runs and judges the files it changes; a crew agent may not apply a patch the hook cannot read, such as one piped in. A git command whose name is held in a variable (`$GIT push origin main`) is judged as git. It cannot see what is decided at run time: a subcommand or path held in a variable, a script in another language that works out its own paths, or a recursive tool such as `grep -r` or `tar` reading a secret it was not pointed at.
- **Native deny rules are the same kind of thing.** Claude Code documents that a Bash deny rule stops the usual spelling of a command and not, for example, `git -C . push`. The hook covers many of those spellings; neither is a security boundary around a program.
- **For a boundary, use the sandbox.** Claude Code's sandbox limits the filesystem and network at the OS level, whatever the command text says. With it on, Claude Code applies the `Read` deny rules from your settings to every shell command, which closes the `grep -r` and `tar` gap for secrets. Skeleton Crew is the policy layer on top, and it knows things the sandbox does not: roles, branches and which tests are established.

`/skeleton-crew:doctor` reports whether the deny rules are in a settings file, whether the sandbox is on, whether an allow rule pre-approves something the policy blocks, and which paths no role owns.

Every spelling the hook is known to catch, and the ones it is known to miss, are listed in [tests/test_bypass_matrix.py](tests/test_bypass_matrix.py).

### Checking that role rules reach your agents

The hook recognises a role by the `agent_type` Claude Code passes to hooks: the `name` in the agent file. This is verified for subagents. **Agent-team teammates are not covered yet.** Tested with Claude Code 2.1.332 and in-process teammates: a teammate's `agent_type` is the name the lead gave it (`api-dev`), not the agent type it was spawned with (`crew-backend`), so the hook does not map it to a role. A teammate still gets the gates (merges, protected branches, blocked commands, secrets) but can edit outside its role's paths. Split-pane teammates are untested. A fix that reads the teammate's agent type from the team config is planned for 0.3.0. To see what your own setup passes, add `"trace": true` to `.crew/roster.json`, have a `crew-*` agent make one edit, and read `.crew/guard.log`. Each line shows the `agent_type` received and the role it mapped to. An agent the hook does not recognise gets the gates but not the role rules.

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
  "cross_review": ["shared/client.ts"]
}
```

- Path globs are gitignore-style: `**` crosses directories, a pattern without a slash matches a file name anywhere. Branch patterns match the whole branch name, so `main` does not match `feature/main`.
- `blocked_commands` are regular expressions tested against each command that would run, starting at the command name. `pulumi --stack prod up` matches `\bpulumi\s+up\b`; a commit message that mentions `pulumi up` does not.
- `pr_base` is the branch test integrity compares against. A test the builder added on the current branch stays editable.
- Two builder roles may not own overlapping paths; the roster is rejected if they do.
- `cross_review` lists files imported from more than one area. They are named in the agent files and not enforced.
- The roster never holds credentials.

## Stack skills

Builders preload a short skill for each stack found in their paths: what not to run, how to test, what to say in the report. Shipped: `pulumi`, `terraform`, `react-typescript`, `fastapi`, `go`, `cmake-cpp`, `sql-migrations`. Adding one is a two-file pull request; see [CONTRIBUTING.md](CONTRIBUTING.md).

## What it does not do

- Coordinate agents, plan work or run a pipeline. Agent teams and your own prompts do that.
- Deploy anything, approve anything, or merge anything. Ever.
- Replace Claude Code's permissions, auto mode or sandbox. It sits on top of them.
- Apply role rules to your main session, or to agents it did not generate.
- Run outside Claude Code.

## Development

```bash
python3 tests/run_tests.py -v
claude plugin validate . --strict
```

MIT. See [LICENSE](LICENSE).
