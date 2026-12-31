"""Component-scoped settings. Importing this module never reads credentials."""

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class PawaPaySettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", frozen=True, hide_input_in_errors=True
    )

    pawapay_api_token: SecretStr = Field(repr=False)
    pawapay_base_url: Literal["https://api.sandbox.pawapay.io"] = (
        "https://api.sandbox.pawapay.io"
    )
    http_timeout_seconds: float = Field(default=15, gt=0, le=60, allow_inf_nan=False)

    @field_validator("pawapay_api_token")
    @classmethod
    def validate_token(cls, token: SecretStr) -> SecretStr:
        value = token.get_secret_value()
        if not value or not value.isascii() or any(c.isspace() for c in value):
            raise ValueError("PAWAPAY_API_TOKEN must be a nonempty bearer token.")
        if any(ord(c) < 33 or ord(c) > 126 for c in value):
            raise ValueError("PAWAPAY_API_TOKEN contains invalid characters.")
        return token


def load_pawapay_settings(env_file: Path | None = None) -> PawaPaySettings:
    """Load an explicitly selected dotenv file, with environment taking precedence."""
    return PawaPaySettings(_env_file=env_file, _env_file_encoding="utf-8")
