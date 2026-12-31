# FastAPI service

## Run locally

The API uses the existing PostgreSQL schema. Apply migrations to an explicitly
selected development database before starting the service; this project does not
run migrations automatically.

From `backend`, configure the required environment variables (`DATABASE_URL` and a
unique `AUTH_SECRET_KEY` of at least 32 ASCII bytes). Configure both callback URLs
before enabling PawaPay callbacks, then run:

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
| `WS /conversations/{conversation_id}/voice` | Customer bearer token | Streams audio/text through Gemini Live and the same verified support workflow; requires `GEMINI_API_KEY`. |
| `GET /disputes` | Customer | Lists only owned disputes. |
| `GET /disputes/{dispute_id}` | Customer | Returns 404 for missing or unowned disputes. |
| `POST /webhooks/pawapay/deposits` | PawaPay signed callback | Verifies the raw-body digest and RFC 9421 signature, then validates payload and stored amount/currency. |
| `POST /webhooks/pawapay/refunds` | PawaPay signed callback | Matches a previously registered refund, persists the final status idempotently, and audits discrepancies. |
| `POST /admin/refunds` | Administrator | Registers a refund for manual initiation outside the API; this endpoint never moves funds. |
| `POST /admin/refunds/{provider_refund_id}/rejections` | Administrator | Records an externally confirmed provider rejection, releasing the reserved amount. |
| `GET /admin/agent-runs` | Administrator | Bounded monitoring query. |
| `GET /admin/audit-logs` | Administrator | Bounded audit query. |
| `GET /health` | Public | Readiness check that executes `SELECT 1` against PostgreSQL. |

Validation errors omit submitted field values. Passwords are Argon2id hashed. Tokens
are HS256-signed, expire after 15 minutes by default, and do not carry trusted role
claims. There is no refresh-token system.

## PawaPay callbacks and refunds

Configure `PAWAPAY_DEPOSIT_CALLBACK_URL` and `PAWAPAY_REFUND_CALLBACK_URL` to the exact
HTTPS URLs entered in the PawaPay sandbox dashboard. Signed callbacks are required.
The API verifies the SHA-512 `Content-Digest` over the exact request bytes, validates
the `sig-pp` RFC 9421 signature and expiry, and retrieves/caches PawaPay's sandbox
public keys. It uses the configured callback URL—not the incoming `Host` or forwarded
headers—for signature components. Key retrieval failures fail closed. Keep the
callback clock synchronized and enable signed callbacks in the PawaPay dashboard.

The direct ASGI peer address is also checked against the documented sandbox source
allowlist; `X-Forwarded-For` is ignored. Keep HTTPS at the public ingress and configure
trusted proxies deliberately. Re-check PawaPay's current callback source IP list
before changing environments. The service is currently configured for the sandbox.

PawaPay refund callbacks identify the refund, not the source deposit. An administrator
must first call `POST /api/v1/admin/refunds` with a completed transaction, amount, and
`Idempotency-Key`. The response contains the `provider_refund_id` and original
`provider_deposit_id` needed by an operator-controlled PawaPay refund operation. The
API only tracks and reconciles that operation; it does not initiate refunds or other
money movement. If PawaPay rejects a refund and therefore sends no callback, an
administrator can record that external rejection at
`POST /api/v1/admin/refunds/{provider_refund_id}/rejections`; this requires a reason
and is audit logged.
Amounts reserved by registered or unresolved refunds cannot exceed the completed
deposit, and only one refund per deposit can remain unresolved at a time (as required
by PawaPay). Final callbacks are correlated by refund ID and amount/currency mismatches
move the record to `NEEDS_REVIEW`.

Authentication, payment initiation and administrator refund registration, and support
messages use atomic database-backed limits shared across workers. Defaults are 10
authentication requests, 5 payment/refund-registration requests, and 10 support
messages per principal per minute; `AUTH_REQUESTS_PER_MINUTE`,
`PAYMENT_REQUESTS_PER_MINUTE`, and `SUPPORT_REQUESTS_PER_MINUTE` override them. If
the rate-limit store is unavailable, these operations fail closed. Apply migration
`0003` before deploying these changes. The API has not been deployed or exposed
publicly.

## Gemini Live voice sessions

The standalone synthetic-data prototype is opt-in:

```powershell
Set-Location backend
$env:GEMINI_API_KEY = "<development key>"
uv run python -m sentinelai.voice.prototype --text "Synthetic voice test."
```

It writes the model's 24 kHz mono PCM response to `gemini-live-response.wav`. To send
audio instead, provide an uncompressed, mono, 16-bit PCM WAV file sampled at 16 kHz:

```powershell
uv run python -m sentinelai.voice.prototype --input-wav .\synthetic-input.wav
```

Use synthetic prompts and recordings only. This prototype does not connect to a
customer account or persist its audio. Gemini Live uses the server-side `GEMINI_API_KEY`
and the `v1beta` Live API; credentials are not sent to WebSocket clients.

For an authenticated session, first create a conversation with
`POST /api/v1/conversations`, then connect to
`/api/v1/conversations/{conversation_id}/voice` with an `Authorization: Bearer`
header. The session accepts raw binary PCM frames (16 kHz, mono, signed 16-bit
little-endian), `{"type":"audio_end"}`, `{"type":"text","text":"..."}`, and
`{"type":"end"}`. Server messages include the exact verified `assistant_text`,
transcripts, and base64-encoded 24 kHz PCM audio. Audio is released only when its
transcription matches the verified support response; otherwise the client receives
`audio_unavailable` and the verified text remains available. Audio is not stored.
When enabled, input audio and transcripts are sent to Gemini Live. Use synthetic
data or test accounts until the provider's data-handling terms are approved for the
intended information; never use real customer data with free-tier prototype
credentials.
Only the customer’s active conversation is accepted. Each tool call revalidates the
bearer token, consumes the shared support-message rate limit, and executes the same
ownership-scoped LangGraph workflow used by the text endpoint. Sessions are capped
at five minutes by default (`GEMINI_LIVE_MAX_SESSION_SECONDS`, maximum ten minutes);
new sessions are limited to two per customer per minute
(`VOICE_SESSIONS_PER_MINUTE`). If an `Origin` header is supplied, it must exactly
match an entry in `CORS_ORIGINS`.
