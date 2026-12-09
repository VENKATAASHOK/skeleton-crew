---
name: stack-pulumi
description: Working rules for Pulumi infrastructure code. Preloaded into builders that own Pulumi projects.
user-invocable: false
---
# Pulumi

- Never run `pulumi up`, `destroy`, `refresh`, `import`, `cancel`, `state` or `config set`. The guard blocks them; the lead applies changes.
- `pulumi preview` needs cloud credentials and a backend login. If it cannot run here, say so and leave the preview to the lead or CI rather than claiming the change is safe.
- Test with `pulumi.runtime.set_mocks` (Python) or `pulumi.runtime.setMocks` (TypeScript). Mock-based tests need no credentials and are the check that proves a change.
- Do not rename a project (`name:` in `Pulumi.yaml`) or a stack, and do not change stack references. Both can orphan or re-create resources.
- Keep secrets out of code and config files. Use `pulumi config set --secret` (run by the lead) or an ESC environment, and never print `--show-secrets` output.
- A change to a resource's identity (name, type, provider) is a replacement. Say so in your report so the lead can plan it.
