# Runtime Validation Report

**Target**: `backend`

## Summary

| Step | Status | Exit Code | Details |
|---|---|---:|---|
| Startup | PASS | 0 | FastAPI TestClient started the app; `/health` returned 200 and an unauthenticated protected route returned 401. |
| Integration tests | PASS | 0 | `uv run pytest -q`: 184 passed, 11 skipped. SQLite-backed API tests and offline tests passed. |
| API flow tests | PASS | 0 | 17 API tests cover registration/login, ownership, payments, signed callback verification, refund reconciliation, and rate limiting. Provider calls were mocked. |
| Migration generation | PASS | 0 | Offline Alembic SQL generation reached revision `0003` and included refund, refund-event, and rate-limit tables. |

**Overall**: NEEDS_SIGNOFF — code-level Phase 7 fixes are implemented; live PostgreSQL and PawaPay verification remain outstanding.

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

- `uv run pytest -q` — exit code 0; 184 passed, 11 skipped.
- `uv run ruff check --no-cache src tests migrations` — passed.
- `uv run ruff format --check --no-cache src tests migrations` — passed.
- `uv sync --locked --check` — passed.
- Offline Alembic upgrade SQL generation — passed through revision `0003`; no configured
  database was contacted or migrated.
- API tests use per-test temporary SQLite files and synthetic user/transaction IDs.
- Signed callback tests use an ephemeral P-256 key and mocked PawaPay public-key response;
  the key-fetch URL was separately checked against PawaPay's live sandbox endpoint.

The 11 skipped tests require explicit real-service configuration: two Groq tests, two
PawaPay sandbox tests, and seven PostgreSQL tests. PostgreSQL locking, constraints, and
provider behavior therefore remain unverified in this run.

## Phase 7 implementation and remaining deployment checks

- RFC 9421 `sig-pp` verification now checks the exact request bytes, SHA-512 digest,
  expiry, configured callback URL components, and cached PawaPay P-256 keys. Unknown
  signature labels are ignored; unsigned or invalid callbacks fail closed.
- Refund callbacks correlate by locally registered refund ID, verify amount/currency,
  persist idempotent final events, and move discrepancies to `NEEDS_REVIEW`. Refund
  initiation remains outside the API; administrator registration and provider rejection
  tracking are audit logged.
- Authentication, payment initiation, support messages, and administrator refund
  operations use atomic database-backed rate limits. Migration `0003` is required.
- Callback ingress still requires the configured PawaPay source IP and exact HTTPS
  callback URLs; signed callbacks must be enabled in the sandbox dashboard.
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
integration: PASS — exit_code: 0, passed: 184, failed: 0, skipped: 11; SQLite/offline scope; PostgreSQL and provider integrations unverified
e2e: PASS — exit_code: 0; 17 API flow tests, provider calls mocked, no browser UI
overall: NEEDS_SIGNOFF — Phase 7 fixes implemented; PostgreSQL/provider setup and deployment verification remain outstanding
```
