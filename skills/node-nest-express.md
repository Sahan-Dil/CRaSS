# Node.js / NestJS / Express Skill

- Preserve existing layered separation (Controller / Router -> Service -> Repository / Model).
- Validate every incoming request DTO (`class-validator`, `zod`, or `joi`) and return consistent HTTP error shapes.
- Keep DB schema changes strictly inside versioned migrations and document new tables/columns in `docs/PROJECT_HANDBOOK.md`.
- Add unit or integration test coverage for new endpoints and bugfixes.
