# FastAPI service

## Run locally

The API uses the existing PostgreSQL schema. Apply migrations to an explicitly
selected development database before starting the service; this project does not
run migrations automatically.

From `backend`, configure the required environment variables (`DATABASE_URL` and a
unique `AUTH_SECRET_KEY` of at least 32 ASCII bytes), then run:

```powershell
uv sync --locked
uv run uvicorn sentinelai.api.main:create_app --factory --env-file ..\.env --reload
```

Keep the secret in the ignored root `.env` or a secret manager. Do not reuse the
example value or expose it in logs. `CORS_ORIGINS` is an explicit JSON array of
origins, for example `["https://app.example.com"]`; it defaults to no browser
origins and does not accept `*`.

## Routes

All application endpoints are under `/api/v1` except `/health`.

| Route | Authorization | Notes |
|---|---|---|
| `POST /auth/register` | Public | Creates a customer account; role is never accepted from the request. |
| `POST /auth/login` | Public | Returns a short-lived bearer access token. |
| `GET /users/me` | Customer or administrator | Identity and role are loaded from the database for each request. |
| `POST /payments` | Customer | Requires a UUID `Idempotency-Key`; persists before calling PawaPay. Provider acceptance is not final payment success. |
| `GET /transactions` | Customer | Returns only the authenticated customer's records. |
| `GET /transactions/{transaction_id}` | Customer | Returns 404 for missing or unowned records. |
| `POST /conversations` | Customer | Creates an owned support conversation. |
| `GET /conversations` | Customer | Lists only owned conversations. |
| `GET /conversations/{conversation_id}` | Customer | Reads an owned conversation and its messages. |
| `POST /conversations/{conversation_id}/messages` | Customer | Runs the verified LangGraph workflow; requires Groq and PawaPay configuration. |
| `GET /disputes` | Customer | Lists only owned disputes. |
| `GET /disputes/{dispute_id}` | Customer | Returns 404 for missing or unowned disputes. |
| `POST /webhooks/pawapay/deposits` | PawaPay source IP | Validates payload and stored amount/currency, records idempotent events, and audits discrepancies. |
| `POST /webhooks/pawapay/refunds` | Disabled | Returns 501; refund records and processing are not implemented. Do not configure this callback. |
| `GET /admin/agent-runs` | Administrator | Bounded monitoring query. |
| `GET /admin/audit-logs` | Administrator | Bounded audit query. |
| `GET /health` | Public | Readiness check that executes `SELECT 1` against PostgreSQL. |

Validation errors omit submitted field values. Passwords are Argon2id hashed. Tokens
are HS256-signed, expire after 15 minutes by default, and do not carry trusted role
claims. There is no refresh-token system.

## PawaPay callbacks

The current [PawaPay callback guide](https://docs.pawapay.io/v2/docs/what_to_know#callbacks)
documents sender IP allowlisting and callback delivery behavior; it does not define a
signed-message header. Deposit callbacks are accepted only from PawaPay's documented
sandbox IP (`3.64.89.224/32`). The API also validates the callback's deposit ID,
amount, currency, and state transition before applying it. Duplicate delivery does
not create another payment event.

The application checks the direct ASGI client address and ignores
`X-Forwarded-For`. Keep the callback endpoint behind HTTPS and configure the public
ingress firewall to allow the documented PawaPay sandbox source. If a reverse proxy
is used, configure its trusted-proxy settings deliberately so the application sees
the actual verified peer address; never trust a forwarding header from arbitrary
clients. Re-check PawaPay's current source IP list before changing environments.

Refund callbacks remain disabled because the persistence model does not yet include
refund records. Authentication and payment endpoints also require an upstream rate
limiter before public deployment. The API has not been deployed or exposed publicly.
