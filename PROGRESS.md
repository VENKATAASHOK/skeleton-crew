# Progress

The running record for Skeleton Crew. Each milestone adds a section: what was
built, what was verified, what changed from the spec, and open issues. Ideas
outside the current milestone go under "Later".

Branch and commit workflow for this repository: Claude Code works on a
`feature/skeleton-crew-m<N>` branch and leaves the changes uncommitted. The
lead reviews, commits and pushes. This replaces the spec's ground rule 7
(commit in small steps and open a pull request) at the lead's instruction.

## Decisions from the lead (2026-11-30)

| Question | Decision |
| --- | --- |
| License | MIT |
| Hosting and author | GitHub, personal account. Author `Ashok <mvashok554@gmail.com>`. Repository `https://github.com/VENKATAASHOK/skeleton-crew` (confirmed by the lead) |
| Git host support | Host-agnostic from the first version: GitHub via `gh` and Bitbucket via its REST API, chosen from the remote URL. This widens Milestone 1 (see below) |
| Branch naming | `feature/skeleton-crew-m<N>`, no Jira key; Claude Code never commits |
| Python | Python 3.9 or later, standard library only, is acceptable. The machine has 3.13 |

Context for the git-host decision: the first adopting project, gsl-cloud, is
hosted on Bitbucket with Bitbucket Pipelines, and the `gh` CLI is not installed
on the lead's machine.

## Where the current docs differ from the spec

Checked against https://code.claude.com/docs on 2026-11-30 with Claude Code 2.1.292.

| Spec says | Docs say | Effect |
| --- | --- | --- |
| Do not add a `settings.json` at the plugin root that sets a default agent | Plugins have no `settings.json` of their own. Per-plugin options are declared in `plugin.json` under `userConfig` and stored in the user's settings under `pluginConfigs`. `agent` is a session-level setting only | The warning is moot. Nothing to avoid |
| Verify how a slash command appears to `UserPromptSubmit`, and whether `UserPromptExpansion` is better; fall back to a typed phrase if needed | `UserPromptSubmit` receives the literal text in `prompt_text` (before any expansion) plus a `slash_commands` array and a `skill_invocation` object. There is no `UserPromptExpansion` event. The hook can block the prompt or add context | `/skeleton-crew:approve plan` is visible to the hook as written. No fallback needed. Default timeout for this event is 30 seconds, so `record_approval.py` must be quick |
| Use `model: inherit` for the command center, architect and reviewer | `inherit` appears in the docs' own examples but is not documented as a value. Documented aliases are `sonnet`, `opus`, `haiku`, `fable`, plus full model ids | Keep `inherit`; prove it in Milestone 1 and fall back to omitting `model` if it is rejected |
| `claude plugin validate . --strict` passes | `--strict` turns warnings into failures: unknown top-level fields, non-kebab-case names, missing `version`, `description` or `author`. When `.claude-plugin/marketplace.json` exists, `validate .` validates the marketplace manifest; the plugin manifest and component folders are validated by naming them | `version`, `description` and `author` are mandatory for us. Run three validations, not one (see evidence below) |
| Hook commands receive `CLAUDE_PLUGIN_ROOT` and `CLAUDE_PROJECT_DIR` | Also `CLAUDE_PLUGIN_DATA`, a persistent per-plugin data directory, and `CLAUDE_PLUGIN_OPTION_<KEY>` per `userConfig` option. None of these reach commands the model runs through Bash. `${CLAUDE_PLUGIN_ROOT}` is expanded inside skill and agent markdown | Confirmed as the spec expects. `CLAUDE_PLUGIN_DATA` is an option for `guard.log` |
| The subagent `skills` field preloads the full content of each skill | Docs say skills are "preloaded into context" without stating "full" or whether unlisted skills remain discoverable | Treat as confirmed in practice; verify in Milestone 1 |
| Hook matcher for edit tools and Bash | Matchers are pipe-separated exact names or regex, e.g. `Edit|Write|MultiEdit|NotebookEdit|Bash`. `MultiEdit` is still a valid name. Blocking is exit code 2, or JSON `hookSpecificOutput.permissionDecision: "deny"` with `permissionDecisionReason` | As the spec expects |
| Marketplace install from the repository | A repository can be plugin and marketplace at once with plugin source `./`. Marketplace sources accept local paths and any Git URL (`https://`, `git@`), not only GitHub | Confirmed. Bitbucket-hosted marketplaces work |

Confirmed without change: manifest at `.claude-plugin/plugin.json` with components
at the plugin root; components namespaced `skeleton-crew:<name>`; a root
`CLAUDE.md` is not loaded (and `validate` warns about one); `permissionMode`,
`hooks`, `mcpServers` and `initialPrompt` are ignored in plugin agents;
plugin hooks run inside subagents with `agent_id` and `agent_type` in the input
and absent in the main session; `claude --plugin-dir .` loads a plugin for one
session; `claude --agent skeleton-crew:command-center` starts a session as that
agent; the spawning tool is named `Agent` and subagents may nest three deep;
`isolation: worktree` exists; SKILL.md should stay under 500 lines; plugin
evals live in `evals/<case>/prompt.md` with `graders/*.md` and run with
`claude plugin eval .`.

## Milestone 0: skeleton and manifests

Status: built on 2026-11-30, awaiting the lead's review.

Built:

- `.claude-plugin/plugin.json` (name, version 0.1.0, description, author, license, repository, homepage, keywords)
- `.claude-plugin/marketplace.json` with one entry, source `./`
- `hooks/hooks.json`, empty `hooks` map with a description
- `skills/conventions/SKILL.md`, 100 lines, `user-invocable: false`
- `tests/run_tests.py` (unittest discovery, puts `scripts/` on the path) and `tests/test_manifests.py` (11 tests: manifests parse and carry the strict-mode fields, marketplace points at this plugin with matching version, hooks.json shape, every skill has frontmatter matching its folder and is under 500 lines, agent files have frontmatter once they exist)
- `README.md`, `LICENSE` (MIT), `PROGRESS.md`, `.gitignore`, `SPEC.md` exported from the design doc
- Empty `scripts/`, `templates/`, `docs/` folders for later milestones (Git will not track them until they hold files)

Acceptance criteria and evidence:

- [x] `claude plugin validate . --strict` passes. Output: `Validating marketplace manifest … ✔ Validation passed`, exit 0. Also `claude plugin validate .claude-plugin/plugin.json --strict` and `claude plugin validate skills --strict`, both `✔ Validation passed`, exit 0.
- [x] The plugin loads with `claude --plugin-dir .` and the conventions skill appears. `claude -p --plugin-dir . --model haiku "List every skill … starting with skeleton-crew"` answered `skeleton-crew:conventions`.
- [x] The marketplace can be added from the local path and the plugin installs from it. `claude plugin marketplace add /Users/ashok/gpr/gsl/skeleton-crew` → `Successfully added marketplace: skeleton-crew`. `claude plugin install skeleton-crew@skeleton-crew` → `Successfully installed plugin: skeleton-crew@skeleton-crew (scope: user)`. `claude plugin details skeleton-crew` showed `Skills (1) conventions`, `Agents (0)`, `Hooks (0)`, always-on cost ~103 tokens. Both were then uninstalled and removed to leave the machine clean.
- [x] `PROGRESS.md` lists every place the current docs differ from the spec. See the table above.
- Test suite: `python3 tests/run_tests.py -v` → `Ran 11 tests … OK (skipped=1)`; the skipped test waits for agent files in Milestone 1.

Changed from the spec in this milestone:

- No commits or pull request by Claude Code (lead's rule, see top).
- `hooks/hooks.json` carries a `description` field beside the empty `hooks` map; validation accepts it.

## Scope changes agreed for later milestones

- **Milestone 1** gains a git-host adapter: `scripts/githost.py` detects GitHub or Bitbucket from the `origin` URL and exposes push, create pull request, post review comment and read pull request. GitHub uses `gh`; Bitbucket uses the REST API through `urllib` with an app password from the environment. The open-pr and review skills call the adapter, never `gh` directly. The fixture repository tests must cover both hosts, Bitbucket with a stub server.

## Later

- Store `guard.log` under `CLAUDE_PLUGIN_DATA` instead of `.crew/guard.log` so it is not committed with the project.
- Add the design proposal ("Agentic Engineering Platform: agents, philosophy and applications") to `docs/` in Milestone 5 as the philosophy page.
- Evaluate the `fable` model alias for the reviewer once costs are known.
- Mobile developer and one-builder-per-domain rosters (out of scope for v1, per spec).
- Deploying to staging and production, autonomy levels (v2, per spec).

## Open issues

- `model: inherit` is undocumented; see the docs table. To be proven in Milestone 1.
- The GitHub repository `VENKATAASHOK/skeleton-crew` uses the SHA-256 object format (the lead's choice on 2026-11-30), and the local clone was re-initialised to match. Contributors need git 2.42 or later, and some tooling may not yet support SHA-256 repositories; note this in the README before the first public release. The repository has not been pushed to yet. `origin` is set to it. The remote uses the SSH host alias `github-venkataashok` (key `~/.ssh/id_ed25519_venkataashok`), because the default `github.com` key belongs to another account. The public key must be added to the VENKATAASHOK account before the first push.
