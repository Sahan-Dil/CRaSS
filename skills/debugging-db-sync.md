# Live Debugging & DB Sync Skill

- Compress raw error logs deterministically first before calling any LLM to save tokens.
- For DB sync issues, check schema-vs-migration timestamps, uncommitted migration files, and `.env.example` vs `.env` key parity (keys only, never values).
- Always propose read-only verification commands first (`prisma migrate status`, `alembic current`, git diff) before destructive DB operations.
- After fixing a live bug, add a regression test and record the reusable lesson in `skills/learned-patterns.md`.
