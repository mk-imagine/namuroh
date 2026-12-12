# migrations

One folder per schema, named after it (such as `svc_whoami`), applied as that schema's owner; `_admin` creates each service's users and grants. Forward-only, applied by a deploy step before any service starts (ADR 0003). Layout: ADR 0012.

How to name and write a migration, and how the runner applies them: `tools/migrate/README.md`.
