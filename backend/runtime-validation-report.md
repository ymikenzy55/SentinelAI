# Runtime Validation Report

**Generated**: 2026-12-31T14:34:25Z
**Target**: `backend`

## Summary

| Step | Status | Exit Code | Details |
|---|---|---:|---|
| Startup | PASS | 0 | Uvicorn served an isolated app on localhost; `/health` returned 200 and an unauthenticated protected route returned 401. |
| Integration tests | PASS | 0 | `uv run pytest -q`: 178 passed, 11 skipped. SQLite-backed API tests and existing offline tests passed. |
| API flow tests | PARTIAL | 0 | 11 FastAPI TestClient tests exercised registration/login, ownership, idempotent payments, support workflow gating, and callbacks. External provider calls were mocked. |

**Overall**: NEEDS_SIGNOFF

## Environment and capability decisions

- **Docker**: UNAVAILABLE. `Get-Command docker` found no CLI (`Docker: NOT available (CLI missing)`).
- **Node.js**: AVAILABLE, v22.23.1.
- **Playwright**: Not required; this service is API-only and has no browser UI.
- **Infrastructure tier**: SQLite/aiosqlite fallback. Docker-based PostgreSQL was unavailable.
- **Browser tier**: Framework-native HTTP tests; browser E2E is not applicable.

A local PostgreSQL server answered `pg_isready`, but a passwordless read-only connection
failed with `fe_sendauth: no password supplied`. No project `.env` value was read or
used, and no database migration was applied.

## Test evidence

- `uv run pytest -q` — exit code 0; 178 passed, 11 skipped.
- `uv run ruff check --no-cache .` — passed.
- `uv run ruff format --check --no-cache .` — passed.
- `uv sync --locked --check` — passed.
- Uvicorn smoke test — passed with a temporary SQLite session factory; `/health` returned
  200 and `/api/v1/users/me` without credentials returned 401.
- API tests use per-test temporary SQLite files and synthetic user/transaction IDs.

The 11 skipped tests require explicit real-service configuration: two Groq tests, two
PawaPay sandbox tests, and seven PostgreSQL tests. PostgreSQL locking, constraints, and
provider behavior therefore remain unverified in this run.

## Gaps and remaining Phase 7 work

- Refund callback processing is deliberately disabled (HTTP 501) because the schema has
  no refund records. Do not configure a refund callback.
- An upstream rate limiter is still required before public deployment.
- Deposit callback acceptance is restricted to the documented PawaPay sandbox source IP;
  production callback ingress is not configured.
- The database fallback does not verify PostgreSQL-specific runtime behavior.
- Live Groq, PawaPay, and PostgreSQL integrations were not run.

## Verdict

```yaml
environment:
  docker: UNAVAILABLE — Get-Command docker returned no CLI
  node: AVAILABLE — v22.23.1
  playwright: NOT_REQUIRED — API-only service
  infra-tier: FALLBACK(embedded/in-memory) — Docker CLI unavailable; SQLite used for API tests
  browser-tier: NOT_REQUIRED — API-only service
startup: PASS — Uvicorn smoke harness, /health returned 200
integration: PASS — exit_code: 0, passed: 178, failed: 0, skipped: 11; SQLite/offline scope; PostgreSQL and provider integrations unverified
e2e: PARTIAL — exit_code: 0; 11 API flow tests plus live localhost smoke; provider calls mocked, no browser UI
overall: NEEDS_SIGNOFF — core API tests pass; PostgreSQL/provider integration, refund callback, and public rate limiting remain outstanding
```
