# Exercise Digitizer

- Python 3.12 and uv in `backend/`. React, TypeScript and pnpm in `frontend/`.
- Keep HTTP routes thin. The worker owns MinerU I/O. Run migrations with Alembic and retain append-only experiment snapshots.
- Run `cd backend && uv run --frozen pytest` and `cd frontend && pnpm build`. Set `TEST_DATABASE_URL` to a disposable PostgreSQL database for integration tests.
- After API changes, export the OpenAPI contract and run `pnpm api:generate`. Keep credentials, private fixtures and runtime storage out of Git.
