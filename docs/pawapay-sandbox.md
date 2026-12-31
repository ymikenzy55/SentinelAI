# PawaPay sandbox: Phase 2

This increment implements typed deposit initiation and read-only deposit lookup.
It does not receive callbacks, enforce customer ownership, or persist transaction
records.
The CLI is for the merchant developer, not for customers or AI agents.

## Obtain a sandbox token

1. Sign in at https://dashboard.sandbox.pawapay.io/.
2. Open Developers > Callback URLs. The official documentation describes a switch
   for merchants who will poll final status. Enable that option for this increment.
3. Open API tokens and generate a token. These settings require the Technical
   Administration role. If the polling option is unavailable in your dashboard,
   report that; do not register a fabricated callback URL.
4. Add the following to the existing root `.env` without replacing your other keys:

```dotenv
PAWAPAY_API_TOKEN=your_sandbox_token
PAWAPAY_BASE_URL=https://api.sandbox.pawapay.io
HTTP_TIMEOUT_SECONDS=15
```

Keep tokens private. Production URLs are deliberately rejected by this version.
Only these settings are loaded; Groq, Gemini, and database settings are not required.
Environment variables override the explicitly selected dotenv file.

## Verify connectivity

From `backend`:

```powershell
uv sync --locked
uv run python -m sentinelai.integrations.pawapay --env-file ../.env
```

This queries a fresh UUID without creating a payment. The expected result is
`NOT_FOUND`. A successful result verifies authenticated API connectivity, not
payment initiation, settlement, or an actual transaction investigation.

To retrieve a sandbox deposit that belongs to your merchant account:

```powershell
uv run python -m sentinelai.integrations.pawapay --env-file ../.env --deposit-id YOUR_DEPOSIT_UUID
```

The CLI prints only the lookup result and provider-reported status. It does not
print phone numbers, amounts, IDs, credentials, or raw provider errors. Exit codes:
0 for a valid lookup (including NOT_FOUND), 1 for provider failure, 2 for configuration
or command-line errors. Unknown payment statuses are preserved, not interpreted.

The HTTP client retries connection failures at most twice, within an overall
deadline. It does not automatically retry authentication errors, HTTP errors, or
read timeouts. HTTP 429 and 5xx responses are reported as temporarily unavailable.
Redirects are rejected. HTTP 404 is an unexpected response, not the documented
HTTP 200 `NOT_FOUND` envelope. Returned deposit IDs must match the requested ID.

An operator-only sandbox deposit may also be initiated:

```powershell
uv run python -m sentinelai.integrations.pawapay --env-file ../.env --initiate --amount 1.00 --provider MTN_MOMO_GHA --phone-number 233593456789
```

This is a sandbox-only synthetic command. It generates a UUIDv4 deposit ID,
submits exactly 1.00 GHS, and prints only the provider initiation status.
Customers and AI agents must not call this CLI directly. Application services must
persist the transaction before the provider request and map provider outcomes
through the internal state rules.

## Tests

Ordinary tests use synthetic fixtures and HTTPX MockTransport, never live requests:

```powershell
uv run pytest
```

Opt into the separate real sandbox connectivity test after adding the token:

```powershell
$env:SENTINELAI_RUN_SANDBOX = "1"
uv run pytest tests/integration/test_pawapay_sandbox.py -q
Remove-Item Env:SENTINELAI_RUN_SANDBOX
```

## Callback follow-up

The ngrok account will be used when a verified callback receiver is implemented.
No callback receiver or signature verification is included in this increment.
Before enabling callbacks, implement RFC 9421 signature verification, timestamp
checks, replay protection, durable event storage, idempotency, and authorized
transaction mapping. Then register the actual ngrok HTTPS address and enable
signed callbacks. A callback must not be acknowledged as processed before durable
handling.

## Official references

- [Callback configuration](https://docs.pawapay.io/dashboard/other/system_conf/callback_urls)
- [API token setup](https://docs.pawapay.io/dashboard/other/system_conf/api_tokens)
- [Deposit status response](https://docs.pawapay.io/v2/api-reference/deposits/check-deposit-status)
- [Signed callbacks](https://docs.pawapay.io/v2/docs/signatures)

Documentation checked on 2026-12-31. Dashboard availability still needs confirmation
in your merchant account.
