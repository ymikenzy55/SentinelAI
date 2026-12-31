"""Component-scoped settings. Importing this module never reads credentials."""

from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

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


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", frozen=True, hide_input_in_errors=True
    )
    database_url: SecretStr = Field(repr=False)

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr) -> SecretStr:
        from sqlalchemy.engine import make_url
        from sqlalchemy.exc import ArgumentError

        try:
            url = make_url(value.get_secret_value())
            if (
                url.drivername not in ("postgresql", "postgres", "postgresql+psycopg")
                or not url.host
                or not url.database
                or not url.username
            ):
                raise ValueError("Invalid PostgreSQL configuration.")
        except (ArgumentError, ValueError):
            raise ValueError("DATABASE_URL must be a valid PostgreSQL URL.") from None
        return value


def load_database_settings(env_file: Path | None = None) -> DatabaseSettings:
    return DatabaseSettings(_env_file=env_file, _env_file_encoding="utf-8")


class GroqSettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", frozen=True, hide_input_in_errors=True
    )

    groq_api_key: SecretStr = Field(repr=False)
    groq_base_url: Literal["https://api.groq.com/openai/v1"] = (
        "https://api.groq.com/openai/v1"
    )
    groq_model: str = Field(default="openai/gpt-oss-20b")
    groq_timeout_seconds: float = Field(default=30, gt=0, le=60, allow_inf_nan=False)

    @field_validator("groq_api_key")
    @classmethod
    def validate_api_key(cls, key: SecretStr) -> SecretStr:
        value = key.get_secret_value()
        if not value or not value.isascii() or any(c.isspace() for c in value):
            raise ValueError("GROQ_API_KEY must be a nonempty API key.")
        return key

    @field_validator("groq_model")
    @classmethod
    def validate_model(cls, model: str) -> str:
        if not model or model != model.strip() or not model.isascii():
            raise ValueError("GROQ_MODEL must be a canonical ASCII model identifier.")
        if len(model) > 128:
            raise ValueError("GROQ_MODEL is too long.")
        return model


def load_groq_settings(env_file: Path | None = None) -> GroqSettings:
    return GroqSettings(_env_file=env_file, _env_file_encoding="utf-8")


class GeminiLiveSettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", frozen=True, hide_input_in_errors=True
    )

    gemini_api_key: SecretStr = Field(repr=False)
    gemini_live_model: Literal["gemini-live-1"] = "gemini-live-1"
    gemini_live_max_session_seconds: int = Field(default=300, ge=30, le=600)

    @field_validator("gemini_api_key")
    @classmethod
    def validate_api_key(cls, key: SecretStr) -> SecretStr:
        value = key.get_secret_value()
        if not value or not value.isascii() or any(c.isspace() for c in value):
            raise ValueError("GEMINI_API_KEY must be a nonempty API key.")
        return key


def load_gemini_live_settings(env_file: Path | None = None) -> GeminiLiveSettings:
    return GeminiLiveSettings(_env_file=env_file, _env_file_encoding="utf-8")


class AuthSettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", frozen=True, hide_input_in_errors=True
    )

    auth_secret_key: SecretStr = Field(repr=False)
    access_token_minutes: int = Field(default=15, ge=1, le=60)
    cors_origins: list[str] = Field(default_factory=list)
    auth_requests_per_minute: int = Field(default=10, ge=1, le=1000)
    payment_requests_per_minute: int = Field(default=5, ge=1, le=1000)
    support_requests_per_minute: int = Field(default=10, ge=1, le=1000)
    voice_sessions_per_minute: int = Field(default=2, ge=1, le=100)

    @field_validator("auth_secret_key")
    @classmethod
    def validate_auth_secret_key(cls, secret: SecretStr) -> SecretStr:
        value = secret.get_secret_value()
        if not value.isascii() or len(value.encode("utf-8")) < 32:
            raise ValueError("AUTH_SECRET_KEY must contain at least 32 ASCII bytes.")
        return secret

    @field_validator("cors_origins")
    @classmethod
    def validate_cors_origins(cls, origins: list[str]) -> list[str]:
        for origin in origins:
            parsed = urlsplit(origin)
            if (
                origin == "*"
                or origin != origin.strip()
                or parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.path
                or parsed.query
                or parsed.fragment
                or parsed.username
                or parsed.password
            ):
                raise ValueError("CORS_ORIGINS must contain explicit HTTP origins.")
        return origins


def load_auth_settings(env_file: Path | None = None) -> AuthSettings:
    return AuthSettings(_env_file=env_file, _env_file_encoding="utf-8")


class PawaPayCallbackSettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", frozen=True, hide_input_in_errors=True
    )

    pawapay_deposit_callback_url: str
    pawapay_refund_callback_url: str

    @field_validator(
        "pawapay_deposit_callback_url",
        "pawapay_refund_callback_url",
    )
    @classmethod
    def validate_callback_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if (
            value != value.strip()
            or parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.fragment
        ):
            raise ValueError("PawaPay callback URLs must be explicit HTTPS URLs.")
        try:
            port = parsed.port
        except ValueError:
            raise ValueError("PawaPay callback URL has an invalid port.") from None
        if port == 0:
            raise ValueError("PawaPay callback URL has an invalid port.")
        return value


def load_pawapay_callback_settings(
    env_file: Path | None = None,
) -> PawaPayCallbackSettings:
    return PawaPayCallbackSettings(_env_file=env_file, _env_file_encoding="utf-8")
