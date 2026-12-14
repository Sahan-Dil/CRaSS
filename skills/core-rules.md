# Core Engineering Rules (Shared Across All CRaSS Projects)

- Never use the em-dash character anywhere in code, comments, or docs; use a regular hyphen `-`.
- Never run `git commit`, `git push`, or `git merge` automatically. Leave all changes cleanly on the task branch so the owner can inspect diffs in VS Code and commit only when they explicitly approve.
- Always inspect at least 2 existing sibling files in the target project before adding new code and match naming, folder structure, validation, and error handling conventions.
- Every new screen, route, or API endpoint must enforce existing auth/permission checks and be logged concisely in `docs/PROJECT_HANDBOOK.md`.
- Every feature or bugfix must include automated test cases and pass all project lint, typecheck, and build gates before reaching human review.
