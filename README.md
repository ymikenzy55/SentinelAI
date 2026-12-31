# SentinelAI

Financial customer support, transaction investigation, and AI verification.
Development is incremental; only deterministic amount and currency validation
is implemented so far.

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

No API keys or database connection are needed for this component or its tests.
The root `.env` is ignored by Git and is not loaded by the domain code.
Centralized configuration will be added when an integration needs it.

## Planned integrations

- PawaPay sandbox for payment initiation and investigation.
- Groq for the support and verification agents.
- Gemini Live API free tier for the voice prototype, subject to available quotas.
- PostgreSQL for persistence.
- A local callback endpoint exposed through ngrok during sandbox development.

These integrations are not implemented or verified yet. Real customer information
must not be used in the free-tier voice prototype.
