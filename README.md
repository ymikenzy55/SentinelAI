# SentinelAI

Financial customer support, transaction investigation, and AI verification.
The backend now includes deterministic payment rules, PawaPay sandbox integration,
Groq support and verification agents, a LangGraph workflow, PostgreSQL persistence,
and a versioned FastAPI service with customer authentication and ownership-scoped
routes. See [API setup and security](docs/api.md) and
[database setup and design](docs/database-design.md).

## Current rules

- GHS is the only supported currency in this initial component. Codes must be exact.
- Amounts must be positive, finite `Decimal` values, constructed from strings.
- Values must be representable in whole pesewas (two decimal places). Redundant
  trailing zeros are accepted; excess precision is rejected, never rounded.
- Valid amounts are compared exactly. A mismatch does not itself establish fraud,
  payment failure, or refund eligibility.
- Provider-specific limits and transaction status rules are not yet implemented.

## Development

Python 3.12 and uv are required. In PowerShell:

```powershell
Set-Location backend
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

No API keys or database connection are needed for ordinary tests. The root `.env`
is ignored by Git and is not loaded by domain code. PawaPay settings load only when
the integration is explicitly initialized. See [sandbox setup](docs/pawapay-sandbox.md)
for token creation, the local status probe, and the opt-in real connectivity test.

## Integrations and operational notes

- PawaPay sandbox is used for payment initiation and investigation.
- Groq powers the support and verification agents; the API message route requires
  valid credentials.
- Gemini Live API is selected for the future voice prototype, subject to available
  quotas.
- PostgreSQL is the application database; migrations are explicit and are not run
  automatically at startup.
- During sandbox development, the deposit callback may be exposed through a
  development tunnel such as ngrok, while preserving the provider source-IP check.

PawaPay deposit initiation/status lookup, LangGraph orchestration, customer-support
and independent verification agents, deterministic action policy, PostgreSQL
persistence, and core FastAPI authentication/endpoints are implemented. Deposit
callbacks are restricted to PawaPay's documented sandbox source IP and validated
against stored transaction data. Refund callback processing, rate limiting, voice,
backend acceptance, and deployment remain pending. The policy layer is not a
substitute for authorization checks at execution endpoints. Real customer information
must not be used in the free-tier voice prototype.
