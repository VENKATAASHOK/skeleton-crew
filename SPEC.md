# Skeleton Crew: build spec for Claude Code

Exported from the Claude Doc "Skeleton Crew: build spec for Claude Code" on 2026-11-30. Source: https://claude.ai/artifact/FREar3A6VwPQSvtwNPi81t

## How to use this document

This is the build spec for the first version of Skeleton Crew. It is written for Claude Code to read and execute, one milestone at a time, with the engineering lead approving each milestone.

1. Create an empty Git repository named `skeleton-crew` and open it as a worktree in Orca.
2. Export this document as Markdown and save it in the repository root as `SPEC.md`.
3. Start Claude Code in that worktree and paste the kickoff prompt below.

```text
Read SPEC.md in full before doing anything else.

You are building Skeleton Crew, a Claude Code plugin described in that spec.
Rules for this session:
- Follow the "Ground rules" section exactly, including checking the current
  Claude Code docs before you write any manifest, agent, skill or hook.
- Work on Milestone 0 only. Do not start the next milestone until I approve.
- Before writing code, reply with: (1) your questions from the "Questions for
  the lead" section, (2) anything in the spec that conflicts with the current
  docs, (3) your plan for Milestone 0 as a short task list.
- When the milestone is done, show me the acceptance criteria one by one with
  the evidence for each, then stop.
```

For each later milestone, start a fresh session with: `Read SPEC.md and PROGRESS.md, then do Milestone N under the same rules.`

## What to build

Skeleton Crew is an open-source Claude Code plugin that gives one developer a nine-agent engineering team. The developer acts as the engineering lead: they state what they want, approve the plan and merge the pull request. The agents write the brief, design the change, write the code, test it and review it.

A project adopts it by running an init command that scans the repository and proposes a roster: which agents to use and which paths each one owns. The agents are generic. The roster file makes them fit the project.

### In scope for the first version

- A plugin that installs from a Git-hosted marketplace, plus a template variant generated from the same source for people who prefer to copy files into `.claude/`.
- Claude Code only.
- The pipeline from request to reviewed pull request: brief, plan, build, test, open PR, review.
- Nine agents. The release manager writes a release plan only and deploys nothing.
- Two gates enforced by hooks: plan approval before any code is written, and no merging by agents.
- A roster scan for existing repositories, and a short interview for new ones.
- An example monorepo built by the plugin itself, with its run history kept as the demo.

### Out of scope for the first version

- Deploying anything, including to staging. That is the second version.
- Auto-approval or any relaxed gate. Every gate needs the lead.
- Support for coding tools other than Claude Code.
- A dashboard or any hosted service. State is files in the repository.
- More than one builder working at the same time on one request.
- Hard token budgets. Use turn limits as a simple cap.

## Ground rules

These apply to every milestone.

1. **The current docs win over this spec.** Claude Code's plugin system changes often. Before writing any manifest, agent, skill or hook, read the pages below. Where they disagree with this spec, follow the docs and tell the lead what you changed and why.
2. **Ask, do not guess.** If a requirement is unclear or two requirements conflict, stop and ask the lead.
3. **Build only what the milestone lists.** Record other ideas in `PROGRESS.md` under "Later".
4. **No external dependencies in the plugin.** Scripts use Python 3.9 or later with the standard library only. No pip or npm installs.
5. **Validate before claiming done.** Run `claude plugin validate . --strict` and the test suite, and show the output.
6. **Keep ****`PROGRESS.md`**** current.** After each milestone, record what was built, what was verified, what changed from the spec, and open issues.
7. **Commit in small steps** on a branch per milestone, and open a pull request for the lead to merge. Never merge it yourself.
8. **Prompts are product.** Agent and skill files are the main deliverable. Write them plainly, keep each `SKILL.md` under 500 lines, and state limits as clearly as responsibilities.

### Docs to read first

- [Plugin manifest reference](https://code.claude.com/docs/en/plugins-reference)
- [Subagents](https://code.claude.com/docs/en/sub-agents)
- [Skills](https://code.claude.com/docs/en/skills)
- [Hooks](https://code.claude.com/docs/en/hooks)
- The full index at `https://code.claude.com/docs/llms.txt`, for the pages on creating plugins, plugin components, marketplaces and plugin evals

### Facts this spec relies on

These were checked against the docs on 30 November 2026. Confirm each one before you depend on it.

- The manifest lives at `.claude-plugin/plugin.json`. Every other component sits at the plugin root: `agents/`, `skills/`, `hooks/hooks.json`.
- Plugin components are namespaced by the plugin name, for example `skeleton-crew:architect` and `/skeleton-crew:init`.
- A `CLAUDE.md` at the plugin root is not loaded. Shared instructions must live in a skill.
- In plugin subagents, the `permissionMode`, `hooks` and `mcpServers` frontmatter fields are ignored. Enforcement must come from the plugin's own `hooks/hooks.json`.
- Plugin hooks run inside subagents too, and the hook input carries `agent_id` and `agent_type`, so a hook can tell which agent is making a tool call.
- A `PreToolUse` hook blocks a tool call by exiting with code 2, or by returning a `permissionDecision` of `deny`.
- A `UserPromptSubmit` hook runs when the person submits a prompt, before the model sees it.
- A subagent's `skills` field preloads the full content of each listed skill. Unlisted skills can still be found and invoked.
- Hook commands receive `CLAUDE_PLUGIN_ROOT` and `CLAUDE_PROJECT_DIR`. These are not available to commands run through the Bash tool, so reference `${CLAUDE_PLUGIN_ROOT}` in skill and agent text instead.

## Repository layout

The repository root is the plugin root, and it also holds a one-plugin marketplace so people can install straight from the repository.

```text
skeleton-crew/
├── .claude-plugin/
│   ├── plugin.json            name, version, description, author, license
│   └── marketplace.json       one entry pointing at this repository
├── agents/                    nine agent files, one per role
│   ├── command-center.md
│   ├── architect.md
│   ├── ui-developer.md
│   ├── backend-developer.md
│   ├── data-engineer.md
│   ├── platform-engineer.md
│   ├── tester.md
│   ├── pr-reviewer.md
│   └── release-manager.md
├── skills/                    one folder per skill, each with SKILL.md
├── hooks/
│   └── hooks.json             wires events to the scripts below
├── scripts/                   Python 3, standard library only
│   ├── crewlib.py             shared helpers: load roster, find active request
│   ├── guard_tool.py          PreToolUse: ownership, gates, blocked commands
│   ├── record_approval.py     UserPromptSubmit: writes approval records
│   ├── scan_repo.py           evidence gathering for the roster scan
│   ├── check_ownership.py     checks a diff against the roster before a PR
│   └── build_template.py      generates the template variant
├── templates/                 brief, plan, test report, review, roster
├── examples/
│   └── task-tracker/          the example monorepo, added in Milestone 4
├── evals/                     regression scenarios, added in Milestone 5
├── tests/                     unit tests for everything in scripts/
├── docs/                      philosophy, agents, gates, adopting
├── SPEC.md                    this document
├── PROGRESS.md
├── README.md
└── LICENSE
```

Do not add a `settings.json` at the plugin root that sets a default agent. That would take over every session in any project where the plugin is enabled. The lead starts the team with `claude --agent skeleton-crew:command-center` or with the request skill.

## Project state

All state lives in a `.crew/` folder in the adopting project and is committed to Git. This gives the lead a readable record of every request and lets work resume after an interruption.

```text
.crew/
├── roster.json                 who is on the team and what each one owns
├── vision.md                   the product vision, written with the lead
└── work/
    └── 2026-11-30-add-login/   one folder per request
        ├── state.json
        ├── brief.md
        ├── plan.md
        ├── test-report.md
        ├── review.md
        ├── release-plan.md
        └── approvals/
            └── plan.json       written only by the approval hook
```

### Requests and branches

- A request id is the date plus a short slug, for example `2026-11-30-add-login`.
- Each request has one branch named `crew/<request-id>`. The active request is always derived from the current branch name, never from memory.
- One request runs per checkout. To run requests in parallel, the lead opens one worktree per request, which is how Orca already works.

### roster.json

```json
{
  "version": 1,
  "default_branch": "main",
  "agents": {
    "ui-developer": {
      "owns": ["apps/web/**"],
      "checks": ["npm --prefix apps/web run lint", "npm --prefix apps/web test"]
    },
    "backend-developer": {
      "owns": ["services/api/**"],
      "checks": ["pytest services/api"]
    },
    "data-engineer": {
      "owns": ["pipelines/**"],
      "checks": ["pytest pipelines"]
    },
    "platform-engineer": {
      "owns": ["infra/**", ".github/workflows/**"],
      "checks": ["terraform -chdir=infra fmt -check", "terraform -chdir=infra validate"]
    }
  },
  "test_paths": ["**/tests/**", "**/*.test.*", "**/*_test.py"],
  "blocked_commands": ["terraform apply", "kubectl apply", "helm upgrade"],
  "rework_limit": 2
}
```

Rules for the roster:

- Only builders appear under `agents`. A builder that is absent from the roster is not used.
- No path may match the `owns` patterns of two builders. Loading a roster with an overlap is an error.
- `checks` are the commands a builder must run and pass before handing off.
- `blocked_commands` are denied for every agent in the first version.

### state.json

Holds the request id, title, size (`small` or `standard`), current stage, assigned builders, rework rounds used per loop, the pull request URL once it exists, and a timestamped history of stage changes. Stages are `brief`, `plan`, `awaiting-plan-approval`, `build`, `test`, `pr`, `review`, `awaiting-merge`, `done` and `escalated`.

## Agents

Write one file per agent in `agents/`. Each file states the role, the output it must produce, the limits it must respect, and what it returns to the command center.

| Agent | Job | Output | May write to | Preloaded skills |
| --- | --- | --- | --- | --- |
| command-center | Turns the request into a brief, sizes it, delegates each stage, tracks state, reports to the lead | `brief.md`, `state.json` | `.crew/` only | conventions, intake |
| architect | Designs the change, assigns tasks to builders by owned path, writes the shared contract | `plan.md` | `.crew/` only | conventions, plan |
| ui-developer | Builds front-end changes against the contract | Commits | Paths it owns in the roster | conventions, build |
| backend-developer | Builds services and APIs against the contract | Commits | Paths it owns in the roster | conventions, build |
| data-engineer | Builds pipelines, schemas and transformations against the contract | Commits | Paths it owns in the roster | conventions, build |
| platform-engineer | Builds infrastructure code, CI and deployment configuration | Commits | Paths it owns in the roster | conventions, build |
| tester | Writes and runs tests against the brief's acceptance criteria | `test-report.md`, tests | Test paths and `.crew/` | conventions, test |
| pr-reviewer | Reviews the pull request for correctness, security and scope | `review.md`, PR comment | `.crew/` only | conventions, review |
| release-manager | Writes the release plan and changelog entry. Deploys nothing in this version | `release-plan.md` | `.crew/` only | conventions, release-plan |

### Requirements for every agent file

- **Frontmatter.** Set `name`, a `description` that says when to delegate to it, `tools`, `skills`, `model` and `maxTurns`. Do not rely on `permissionMode` or `hooks`, which plugins ignore.
- **Tools.** The command center needs the tool that spawns subagents. The architect, reviewer and release manager get no edit tool beyond what they need to write their one output file. The reviewer gets read tools, a write tool for its review file, and Bash for `git` and `gh` only.
- **Models.** Use `inherit` for the command center, architect and reviewer, and `sonnet` for builders, tester and release manager. Note in the docs that adopters can change this.
- **No worktree isolation.** Do not set `isolation: worktree`. All agents work in the request's checkout, one at a time.
- **Return format.** Every agent ends with the same short report: what it did, the files it changed, the evidence (commands run and their results), and open questions. The command center reads this report and does not re-read the agent's work.
- **Limits section.** Each file has a "You never" list. The hooks enforce these limits, and the prompt explains them so the agent does not waste turns hitting the hooks.

### Limits by role

- **command-center:** never writes or edits code, never merges, never approves on the lead's behalf, never skips a stage without recording why in `state.json`.
- **architect:** never implements, never assigns a path to a builder that does not own it.
- **builders:** never edit a path outside their ownership, never change the contract alone (they report back and the architect revises it), never run a blocked command, never hand off with a failing check.
- **tester:** never edits non-test code, never weakens or deletes a test to make it pass, never marks a criterion as met without a command result.
- **pr-reviewer:** never edits code, never merges, never approves a PR whose ownership check failed.
- **release-manager:** never runs a deploy command.

## Skills

Skills hold the procedures. Agent files stay short and point to them. Write each as `skills/<name>/SKILL.md`, with templates and scripts referenced by path and not pasted in.

| Skill | Used by | What it contains |
| --- | --- | --- |
| conventions | Every agent, preloaded | The `.crew/` layout, how to find the active request, the report format, the evidence rule, and the limits common to all agents. Set `user-invocable: false` |
| init | The lead | The roster scan and interview. Writes `roster.json` only after the lead accepts |
| vision | The lead | A short interview that writes `.crew/vision.md` |
| request | The lead | Starts a request: creates the branch and work folder, then hands the text to the command center |
| intake | command-center | How to write a brief, how to size a request, when to ask the lead a question |
| plan | architect | The `plan.md` format, how to write a contract, how to assign tasks by ownership |
| build | Builders | Read the plan and contract, implement, run the roster checks, commit, report |
| test | tester | Map each acceptance criterion to a test, run them, write `test-report.md` |
| open-pr | command-center | Run the ownership check, push the branch, create the PR with a body built from the brief, plan and test report |
| review | pr-reviewer | The review checklist, how to post the review, the verdict format |
| release-plan | release-manager | The `release-plan.md` format, including the rollback step |
| status | The lead | Lists every request with its stage and what is waiting on the lead |
| approve | The lead only | Explains the approval commands. Set `disable-model-invocation: true` so no agent can invoke it |

### The init skill in detail

1. If `.crew/roster.json` exists, compare it with the repository and propose changes. Otherwise continue.
2. Run `scripts/scan_repo.py`, which returns evidence as JSON: detected languages and frameworks, top-level directories, test and CI configuration, infrastructure files and ownership files.
3. If the repository is empty or nearly empty, switch to the interview: ask what the product is, who uses it, which platforms it targets and which stack the lead prefers. Then propose a roster and a starting directory layout.
4. Map evidence to builders using the table below. Include a builder only when there is evidence of work for it to own.
5. Show the proposal as a tree, with the evidence for each agent listed as file paths.
6. Let the lead accept, edit or reject each builder. Write `roster.json` only after the lead confirms.
7. Reject any roster where two builders own the same path, and say which paths overlap.

| Evidence | Proposal |
| --- | --- |
| A web front end, such as a React, Vue or Svelte app | ui-developer owns those paths |
| Service code, API routes or an API specification | backend-developer owns those paths |
| Pipelines, SQL migrations, notebooks or transformation projects | data-engineer owns those paths |
| Terraform, Helm charts, Dockerfiles or CI workflows | platform-engineer owns those paths |
| No tests or no CI | A warning, and a suggested first request to add them |
| Paths that no builder would own | Listed as unowned, for the lead to assign |

Extra builders, such as a mobile developer, and splitting one builder per domain are out of scope for this version. When the scan sees evidence for them, it says so and records it for later.

## Gates and hooks

The rule for this project is that gates are enforced by code that runs outside the model. A prompt that says "ask first" is not a gate. Everything in this section is implemented in `hooks/hooks.json` and the scripts it calls.

### The two gates in this version

1. **Plan approval.** No builder may write code for a request until the lead has approved its plan.
2. **No merging by agents.** No agent may merge a pull request or push to the default branch. The lead merges.

### How an approval is recorded

- The lead approves by typing an approval command, for example `/skeleton-crew:approve plan`.
- A `UserPromptSubmit` hook runs `record_approval.py`, which recognises the command, checks that a plan exists for the active request, and writes `approvals/plan.json` with the timestamp, the Git commit of the plan and a hash of `plan.md`.
- If the plan changes after approval, the hash no longer matches and the approval is void. The lead must approve again.
- No model tool call may create or change anything under an `approvals/` folder. The tool guard denies it.

Verify in the hooks docs how a slash command appears to `UserPromptSubmit`, and whether `UserPromptExpansion` is the better event. If neither can see the command reliably, fall back to a plain typed phrase such as `approve plan`, and tell the lead.

### Rules enforced by the tool guard

`guard_tool.py` runs on `PreToolUse` for the edit tools and for Bash. It reads the tool input, the `agent_type`, the roster and the active request's state.

| Rule | Applies to | Denied when |
| --- | --- | --- |
| Approval records are human-only | Every agent, edit tools and Bash | The target path is under an `approvals/` folder |
| Plan gate | Builders and tester | The file is outside `.crew/` and the active request has no valid plan approval |
| Ownership | Builders | The file is outside the paths that builder owns |
| Tests only | tester | The file is outside `test_paths` and `.crew/` |
| State only | command-center, architect, pr-reviewer, release-manager | The file is outside `.crew/` |
| No merging | Every agent, Bash | The command merges a pull request, merges into the default branch, pushes to the default branch or force-pushes |
| Blocked commands | Every agent, Bash | The command matches an entry in `blocked_commands` |

Requirements for the guard:

- Every denial prints a one-line reason that names the rule and says what the agent should do next.
- If there is no `.crew/roster.json`, the guard allows everything. The plugin must not interfere with a project that has not run init.
- If a tool call comes from the main session with no `agent_type`, treat it as the lead working by hand and apply only the approval-record rule and the no-merging rule.
- The guard must be fast and must never crash a session. On an internal error it allows the call and logs the error to `.crew/guard.log`.

### What the hooks cannot catch

A shell command can write a file without using an edit tool, so the ownership rule is not airtight at the moment of writing. Close this with a second check: before a pull request is opened, `check_ownership.py` compares the branch's diff with the roster and the plan. Every changed file must be owned by a builder assigned in the plan, or be a test file, or be under `.crew/`. A failure blocks the pull request and is reported to the lead.

## Pipeline behaviour

This is what happens to one request. The command center drives it and updates `state.json` at every step.

1. **Request.** The lead describes a feature or a bug fix. The request skill creates the branch `crew/<request-id>` and the work folder.
2. **Brief.** The command center writes `brief.md`: goal, context, constraints, acceptance criteria that can each be checked, and what is out of scope. It reads `vision.md` for context. If the request is ambiguous, it asks the lead before writing, with at most three questions.
3. **Sizing.** The command center marks the request `small` or `standard`. Small means one builder, no contract change and a handful of files. Everything else is standard.
4. **Plan.** For a standard request, the architect writes `plan.md`: the approach, tasks per builder in order, the shared contract (API shapes, schemas, config keys), risks, and how each acceptance criterion will be verified. For a small request, the command center writes a short plan with one task and skips the architect.
5. **Plan gate.** The command center presents the plan as a decision: a summary, the options the architect considered and its recommendation. It then stops. Work continues only after the lead approves. If the lead asks for changes, the plan goes back to its author.
6. **Build.** Builders run one at a time in the order the plan gives, with the builder that defines a contract going first. Each one implements its tasks, runs its roster checks, commits and reports. A builder that needs the contract changed stops and reports, and the architect revises the plan, which requires approval again.
7. **Test.** The tester maps every acceptance criterion to at least one test, runs the full set and writes `test-report.md` with the command output. On failure, the work returns to the responsible builder with the failing output.
8. **Pull request.** The command center runs the ownership check, pushes the branch and opens the pull request. The body links the brief, the plan and the test report.
9. **Review.** The reviewer reads the brief, the plan and the diff with fresh context. It writes `review.md`, posts it on the pull request, and gives a verdict of approve or request changes. Requested changes return to the responsible builder, then pass through test again.
10. **Hand-off.** The command center tells the lead the pull request is ready, with the verdict, the test result and anything the lead should look at closely. The lead merges. Agents do not.

### Rework limits

The test loop and the review loop each allow the number of rounds set by `rework_limit`, which defaults to 2. When a loop reaches the limit, the command center sets the stage to `escalated`, stops, and tells the lead what failed, what was tried and what it recommends.

### How the command center talks to the lead

- It reports at stage changes, not at every step.
- When it needs a decision, it gives the options, the trade-off and a recommendation, then waits.
- It never presents a raw diff as a question.
- Its final message for a request is short: the pull request link, the verdict, the test result and any open risk.

### Resuming

A new session on a `crew/` branch reads `state.json` and continues from the recorded stage. Nothing depends on conversation history.

## Milestones

Build in this order. Each milestone ends with a pull request and a stop for the lead's approval. A milestone is done only when every acceptance criterion has evidence.

### Milestone 0: skeleton and manifests

Build: the repository layout, `plugin.json`, `marketplace.json`, an empty `hooks.json`, the conventions skill, `README.md`, `LICENSE`, `PROGRESS.md`, and a test runner for `scripts/`.

- [ ] `claude plugin validate . --strict` passes.
- [ ] The plugin loads with `claude --plugin-dir .` and the conventions skill appears.
- [ ] The marketplace can be added from the local path and the plugin installs from it.
- [ ] `PROGRESS.md` lists every place the current docs differ from this spec.

### Milestone 1: the minimal team

Build: the command-center, backend-developer and pr-reviewer agents. The request, intake, build, open-pr, review, status and approve skills. `crewlib.py`, `record_approval.py` and `guard_tool.py` with the approval-record, plan-gate and no-merging rules. Templates for the brief, plan and review. A hand-written `roster.json` in a small fixture repository under `tests/fixtures/`.

- [ ] In the fixture repository, a small request runs from request to an open pull request with a posted review.
- [ ] Before approval, a builder's attempt to edit code is denied with a clear reason. After the lead approves, it succeeds.
- [ ] Editing `plan.md` after approval voids the approval.
- [ ] An agent's attempt to merge the pull request or push to the default branch is denied.
- [ ] An agent's attempt to write under `approvals/` is denied, through an edit tool and through Bash.
- [ ] Unit tests cover the guard's decisions and the approval hash logic.
- [ ] A new session on the branch resumes from `state.json` at the right stage.

### Milestone 2: the full roster

Build: the architect, ui-developer, data-engineer, platform-engineer, tester and release-manager agents. The plan, test and release-plan skills. The ownership, tests-only, state-only and blocked-commands rules. `check_ownership.py`. Sizing, the contract step, and both rework loops with their limit.

- [ ] A standard request touching two builders' paths runs end to end, with a contract in `plan.md` that both builders followed.
- [ ] A builder editing a path it does not own is denied. A file written through the shell outside ownership is caught by the ownership check before the pull request opens.
- [ ] The tester cannot edit non-test code.
- [ ] A deliberately failing test sends work back to the builder, and reaching the rework limit sets the stage to `escalated` with a report to the lead.
- [ ] A request for changes from the reviewer returns to the builder and passes through test again.
- [ ] A roster with overlapping ownership is rejected with the overlapping paths named.
- [ ] With no `roster.json` present, the plugin blocks nothing.

### Milestone 3: the roster scan

Build: `scan_repo.py`, the init skill and the vision skill.

- [ ] On three fixture repositories (web plus API, data pipelines plus infrastructure, and an empty one) the proposals match the expected rosters stored with the fixtures.
- [ ] Every proposed builder is shown with the file paths that justified it.
- [ ] Nothing is written until the lead accepts, and edits made by the lead during the review are honoured.
- [ ] Running init again on a repository with a roster proposes changes and does not overwrite it.
- [ ] The empty repository triggers the interview and produces a roster and a proposed layout.

### Milestone 4: the example project

Build `examples/task-tracker/` by using the plugin, not by hand: a small task tracker with a web UI, an API, a nightly reporting job and infrastructure code. Run init first, then one request per feature.

- [ ] At least six requests completed through the pipeline, including one bug fix, one small request and one that touched two builders.
- [ ] Each request's `.crew/work/` folder is committed, with brief, plan, approval, test report and review.
- [ ] The example's own tests pass in CI.
- [ ] `PROGRESS.md` lists every prompt or hook problem found while building it, and the fix made.

### Milestone 5: packaging, docs and evals

Build: `build_template.py`, which produces a `.claude/` folder with un-namespaced agents and skills and the hooks wired through project settings. The docs folder. Regression scenarios in `evals/`, using the plugin eval format from the current docs if it fits.

- [ ] The generated template works in a clean repository with no plugin installed, and passes the Milestone 1 gate tests.
- [ ] The template is generated in CI and fails the build if it is out of date.
- [ ] The README takes a new user from install to a first reviewed pull request in under ten minutes of reading and typing.
- [ ] The docs cover the philosophy, each agent, the gates and their limits, adopting on an existing repository, and what the plugin does not do.
- [ ] At least five eval scenarios run from one command and report pass or fail.

## Questions for the lead

Ask these before starting Milestone 0. Do not assume the answers.

1. **License.** MIT or Apache-2.0?
2. **Author details.** What name, email and URL go in `plugin.json`?
3. **Repository location.** Which GitHub account or organisation will host it? The marketplace entry and install instructions depend on this.
4. **Git host tooling.** Is the `gh` CLI installed and signed in on this machine? The open-pr and review skills need it.
5. **Python.** Is Python 3.9 or later acceptable as the only requirement for the hook scripts?

### Choices this spec made that the lead can overrule

| Choice | Reason | Alternative |
| --- | --- | --- |
| The roster is JSON | Python's standard library reads it with no dependency | YAML reads better but needs a parser to be bundled |
| Builders run one at a time in the request's checkout | Avoids merging parallel worktrees, and Orca already gives one worktree per request | Parallel builders with an integration step, in a later version |
| No default agent is set by the plugin | A plugin-wide default would take over unrelated sessions | The template variant can set it per project |
| State is committed to the repository | The lead gets a readable record and work can resume | Keep it out of Git and lose the audit trail |
| The release manager only writes a plan | Deploying is out of scope until the second version | Leave the agent out entirely until then |
| Small requests still need plan approval | The lead asked for no auto-approval at the start | Revisit once the team has been used for real work |
| The name is Skeleton Crew | Chosen as a working name. Trademarks and domains are not yet checked | Rename before the first public release if a clash appears |

### Known risks to watch during the build

- **Hook behaviour may differ from the docs' summary.** Prove each gate with a test in Milestone 1 before building on it.
- **Approval by slash command may not be visible to the hook.** The fallback is a plain typed phrase.
- **Shell writes bypass the edit-tool rules.** The ownership check before the pull request is the backstop, so it must not be skipped.
- **Long requests can exhaust an agent's turns.** Set `maxTurns` generously for builders and have the command center report a turn-limit stop as an escalation, not a failure.
- **Prompt quality decides everything.** Expect to rewrite the agent and skill files several times in Milestone 4, and treat those rewrites as the main work.
