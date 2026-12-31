from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
from pwdlib import PasswordHash
from pwdlib.exceptions import HashVerificationError, UnknownHashError

from sentinelai.core.config import AuthSettings

_password_hash = PasswordHash.recommended()
_JWT_ALGORITHM = "HS256"
_JWT_ISSUER = "sentinelai"


def hash_password(password: str) -> str:
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        raise ValueError("Password must contain between 12 and 128 characters.")
    return _password_hash.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    if not isinstance(password, str) or not isinstance(password_hash, str):
        return False
    try:
        return _password_hash.verify(password, password_hash)
    except (HashVerificationError, UnknownHashError):
        return False


def create_access_token(user_id: UUID, settings: AuthSettings) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": str(user_id),
            "iat": now,
            "exp": now + timedelta(minutes=settings.access_token_minutes),
            "jti": str(uuid4()),
            "iss": _JWT_ISSUER,
        },
        settings.auth_secret_key.get_secret_value(),
        algorithm=_JWT_ALGORITHM,
    )


def decode_access_token(token: str, settings: AuthSettings) -> UUID:
    payload = jwt.decode(
        token,
        settings.auth_secret_key.get_secret_value(),
        algorithms=[_JWT_ALGORITHM],
        issuer=_JWT_ISSUER,
        options={"require": ["exp", "iat", "sub", "jti", "iss"]},
    )
    return UUID(payload["sub"])
