# SentinelAI

Financial customer support, transaction investigation, and AI verification.
Development is incremental. Deterministic amount/currency validation and a read-only
PawaPay sandbox deposit-status client are implemented so far.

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

## Planned integrations

- PawaPay sandbox for payment initiation and investigation.
- Groq for the support and verification agents.
- Gemini Live API free tier for the voice prototype, subject to available quotas.
- PostgreSQL for persistence.
- A local callback endpoint exposed through ngrok during sandbox development.

Only read-only PawaPay status lookup is implemented. Other integrations, payment
initiation, persistence, and signed callbacks remain pending. Real customer
information must not be used in the free-tier voice prototype.
