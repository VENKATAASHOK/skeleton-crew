---
name: stack-fastapi
description: Working rules for Python API services (FastAPI, Flask, Django, Starlette). Preloaded into backend builders.
user-invocable: false
---
# Python API services

- Run the project's pytest suite from the directory the project's CI uses; coverage paths often depend on it. Report output verbatim.
- Validate request bodies with the framework's models. Do not accept raw dicts at the boundary.
- Keep cloud SDK and infrastructure calls out of request handlers; put them behind a service module the task names.
- Never gate authorisation on an email domain or a hard-coded user list. Use the project's role mechanism.
- Database schema changes go through the project's migration tool as a new migration file. Do not edit an applied migration.
- Do not add dependencies without saying why in the report.
