---
name: stack-sql-migrations
description: Working rules for SQL schema migrations (Flyway, Alembic, Prisma, dbt). Preloaded into data builders.
user-invocable: false
---
# SQL migrations

- Never run `migrate`, `upgrade`, `clean`, `repair` or `undo` against a real database. The guard blocks them. Migrations are applied by the lead or CI.
- Add a new migration file; never edit one that has been applied. Versions are append-only.
- Every migration that drops or renames a column needs a stated rollback and a note on data loss in the report.
- Check against a throwaway database (testcontainers or a local Postgres) when the project supports it, and report the command and output.
- Keep migration SQL free of environment-specific names (account ids, hostnames).
