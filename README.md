# Skeleton Crew

A Claude Code plugin that gives one developer a nine-agent engineering team.

You are the engineering lead. You say what you want, approve the plan and merge
the pull request. The agents write the brief, design the change, write the code,
test it and review it. The gates that keep you in charge are enforced by hooks,
not by prompts that say "ask first".

> Status: pre-release. Milestone 0 of 5 (repository skeleton and manifests).
> Nothing here runs a request yet. See [PROGRESS.md](PROGRESS.md) for what
> exists and [SPEC.md](SPEC.md) for the full build spec.

## The team

| Agent | Job | Never does |
| --- | --- | --- |
| command-center | Turns your request into a brief, routes work, tracks state, reports to you | Writes code, merges, approves on your behalf |
| architect | Designs the change and writes the contract the builders share | Implements |
| ui-developer | Front-end changes against the contract | Edits paths it does not own |
| backend-developer | Services and APIs against the contract | Edits paths it does not own |
| data-engineer | Pipelines, schemas and transformations | Runs against production data |
| platform-engineer | Infrastructure code, CI and deploy configuration | Applies infrastructure |
| tester | Tests every acceptance criterion and reports the output | Edits non-test code, weakens a test |
| pr-reviewer | Reviews the pull request for correctness, security and scope | Edits code, merges |
| release-manager | Writes the release plan and changelog | Deploys (in this version, anything) |

A project keeps only the builders it needs. An `init` command scans the
repository and proposes the roster with the evidence behind each suggestion.

## Principles

1. The lead decides, the agents execute.
2. Brief before code.
3. Contracts, not conversations.
4. Separation of duties: whoever wrote the code does not test or review it.
5. Evidence over claims.
6. Gates are enforced by machinery, not prompts.
7. Small, reversible changes.
8. Proportionate effort: small requests take the short path.

## Install

Skeleton Crew is a plugin and its own one-plugin marketplace.

```bash
# From a clone, for local testing of one session
claude --plugin-dir /path/to/skeleton-crew

# As a marketplace, from GitHub
claude plugin marketplace add https://github.com/VENKATAASHOK/skeleton-crew
claude plugin install skeleton-crew@skeleton-crew

# Or from a local clone
claude plugin marketplace add /path/to/skeleton-crew
claude plugin install skeleton-crew@skeleton-crew
```

The marketplace source can be any Git URL (`https://` or `git@`), so GitHub,
Bitbucket and other hosts all work.

## Requirements

- Claude Code 2.1 or later.
- Python 3.9 or later for the hook scripts. Standard library only, nothing to install.
- For opening and reviewing pull requests (from Milestone 1): the `gh` CLI for
  GitHub repositories, or a Bitbucket app password for Bitbucket repositories.

## Layout

```text
.claude-plugin/   plugin.json and marketplace.json
agents/           one file per agent (Milestone 1 onwards)
skills/           procedures the agents follow; conventions is preloaded by all
hooks/            hooks.json wires the gate scripts to Claude Code events
scripts/          Python 3 hook scripts and helpers, standard library only
templates/        brief, plan, test report, review and roster templates
tests/            unit tests; run with python3 tests/run_tests.py
docs/             philosophy, agents, gates, adopting (Milestone 5)
```

## Development

```bash
python3 tests/run_tests.py -v
claude plugin validate . --strict
```

Build order and acceptance criteria are in [SPEC.md](SPEC.md). Progress,
decisions and deviations from the spec are in [PROGRESS.md](PROGRESS.md).

## License

MIT. See [LICENSE](LICENSE).
