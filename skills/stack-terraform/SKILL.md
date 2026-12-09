---
name: stack-terraform
description: Working rules for Terraform and OpenTofu code. Preloaded into builders that own Terraform directories.
user-invocable: false
---
# Terraform

- Never run `apply`, `destroy`, `import`, `taint` or `state` commands. The guard blocks them; the lead applies.
- `terraform fmt -check`, `terraform validate` and `terraform plan` (if credentials exist) are the checks. Report the plan summary line (add, change, destroy) verbatim.
- A destroy in the plan is a finding for the lead, not something to accept silently.
- Do not edit state files, backend blocks or provider versions unless the task says so.
- Keep secrets in variables marked `sensitive`, never in `.tfvars` committed to the repo.
