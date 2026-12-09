# Contributing

The whole plugin is Python 3.9 standard library plus Markdown. No build step.

```bash
python3 tests/run_tests.py -v          # unit tests
claude plugin validate . --strict      # manifest and component validation
claude --plugin-dir .                  # load it for one session
```

## Good first contributions

- **A stack skill.** Add `skills/stack-<name>/SKILL.md` with `user-invocable: false`. Say only what the model does not already do reliably: tool commands with safety semantics, the project's test conventions, the review checklist. Then map the stack in `ROLE_OF_STACK` in `scripts/scan_repo.py` and add a detection rule if the manifest is new.
- **A detection rule.** `MANIFESTS`, `refine_stack` and `detect_commands` in `scripts/scan_repo.py`. Add a fixture under `tests/fixtures/` and an assertion in `tests/test_scan.py`.
- **A guard rule.** Add it to `scripts/guard.py` with a test in `tests/test_guard.py`. Decide whether it is a safety rule (fails closed) or a role rule (fails open) and put it in the right block of `decide()`.

## Rules

- Every proposal the scanner makes carries evidence (a file path or "always"). No evidence, no line.
- The guard must never crash a session and must stay fast. It runs before every edit and shell command.
- Nothing repo-specific goes into the plugin. Project values live in the project's `.crew/roster.json`.
