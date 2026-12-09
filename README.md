# Skeleton Crew

**Guardrails and a generated agent team for Claude Code.**
Agents can't merge, can't push to protected branches, can't run deploys, can't read secrets and can't edit code they don't own. Enforced by a hook that runs before every tool call, not by a prompt that says "ask first".

Run `init` and it scans your repository, proposes a team of builders by area with the files that justify each one, and writes the agents and the gates. You stay the engineering lead.

> Status: 0.1.0, pre-release. The guard and the scanner work and are tested. The request pipeline (brief, plan approval, build, test, review) is the next release.

## Install

```bash
claude plugin marketplace add https://github.com/VENKATAASHOK/skeleton-crew
claude plugin install skeleton-crew@skeleton-crew
```

Or for one session from a clone: `claude --plugin-dir /path/to/skeleton-crew`.

Requirements: Claude Code 2.1 or later, Python 3.9 or later. Standard library only, nothing to install.

## What you get the moment it is installed

With no configuration at all, every session and every subagent is denied:

| Attempt | Result |
| --- | --- |
| `git push origin main`, `git push` while on `main` or `master` | denied: protected branch |
| `git push --force`, `-f`, `--force-with-lease` | denied: no force push |
| `git merge x` while on a protected branch, `gh pr merge` | denied: agents do not merge |
| `git commit --no-verify` | denied: skips your own hooks |

Each denial comes back to the model as one line naming the rule and what to do instead. Denials are logged to `.crew/guard.log` once a `.crew/` folder exists.

## Set up a team: `/skeleton-crew:init`

```
/skeleton-crew:init
```

The scan is static Python, no model calls. It reads manifests, CI config, scripts and imports, and proposes:

- **Builder roles by area.** A `package.json` with React makes a `ui` role owning that directory. A `pyproject.toml` with FastAPI makes a `backend` role. `Pulumi.yaml` or `*.tf` makes `infra`. Migrations and dbt make `data`. `CMakeLists.txt` makes `native`. Each role lists the check commands found for its paths and the stack skills it should preload.
- **A tester** that may edit only test paths, and **a reviewer** that edits nothing.
- **Protected branches**, from your default branch and from CI config that deploys on push.
- **Blocked commands**, from deploy scripts and pipelines found in the repo: `pulumi up`, `terraform apply`, `kubectl apply`, `docker push`, `flyway migrate` and so on.
- **Deny-read paths** for `.env` files, keys, certificates and config with encrypted secrets.
- **Shared contracts**: files imported from more than one area, flagged for cross review.

Every line carries its evidence. Nothing is written until you accept. Then it writes:

```
.crew/roster.json            the team and the gates; the guard reads this
.crew/repo-map.json          everything the scan found
.crew/team.html              the team chart, for sharing
.crew/deny-rules.json        permission deny rules for a second layer
.claude/agents/crew-*.md     one agent per role
```

Agent files have a managed block that re-scans regenerate. Everything outside it is yours to edit. Re-running `init` on a repo with a roster refuses to overwrite unless you say so.

Add `--verify` to run each detected check command and mark it verified or failed before you decide.

## Rules the guard enforces

| Rule | Who | Denied when |
| --- | --- | --- |
| Protected branches | everyone | push, merge into, hard reset or delete a protected branch |
| No force push | everyone | any `--force` variant |
| Commit and push policy | everyone | `agents_may_commit` or `agents_may_push` is false in the roster |
| Blocked commands | everyone | the command matches a `blocked_commands` pattern |
| Deny read | everyone | the path matches `deny_read`, through a file tool or a shell command |
| Human-only config | any agent | editing `.crew/roster.json` or `.claude/settings*.json` |
| Ownership | builders | editing a path the role does not own |
| Tests only | tester | editing a path outside `test_paths` |
| Read only | reviewer | any edit |
| Test integrity | builders | changing or removing an existing test (adding one is fine) |

The first six are safety rules: if the guard hits an internal error while checking them, the call is denied. The last four are role rules: an error there allows the call and logs it, so a bug in this plugin never stops you working.

The guard recognises agents by the `agent_type` Claude Code passes to hooks. Agents from other plugins, or ones you wrote yourself, get the safety rules but not the role rules.

## The second layer

Plugins cannot ship permission rules, and a shell command can do things a path check cannot see. `init` writes `.crew/deny-rules.json` for you to merge into `.claude/settings.json` or `.claude/settings.local.json`, and `/skeleton-crew:doctor` tells you whether they are there and whether any allow rule conflicts with the blocked commands. Turn on Claude Code's sandbox for OS-level limits.

## Roster reference

```json
{
  "protected_branches": ["main", "release/*"],
  "pr_base": "main",
  "agents_may_commit": true,
  "agents_may_push": true,
  "builders_may_edit_tests": false,
  "blocked_commands": ["\\bpulumi\\s+(up|destroy)\\b"],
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

Globs are gitignore-style: `**` crosses directories, a pattern without a slash matches a file name anywhere. Two builder roles may not own overlapping paths; the roster is rejected if they do. The roster never holds credentials.

## Stack skills

Builders preload a short skill for each stack found in their paths: what not to run, how to test, what to say in the report. Shipped: `pulumi`, `terraform`, `react-typescript`, `fastapi`, `go`, `cmake-cpp`, `sql-migrations`. Adding one is a two-file pull request; see [CONTRIBUTING.md](CONTRIBUTING.md).

## What it does not do

- Deploy anything, approve anything, or merge anything. Ever.
- Replace Claude Code's own permissions, sandbox or plan mode. It sits on top of them.
- Promise that a path check catches every shell trick. That is what the second layer and the sandbox are for.
- Run outside Claude Code.

## Development

```bash
python3 tests/run_tests.py -v
claude plugin validate . --strict
```

MIT. See [LICENSE](LICENSE).
