from datetime import UTC, datetime, timedelta
from secrets import token_bytes, token_hex

import jwt
from cryptography.exceptions import InvalidKey
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from jwt.exceptions import InvalidTokenError
from pydantic import SecretStr

ACCESS_TOKEN_TTL_SECONDS = 15 * 60
_JWT_ALGORITHM = "HS256"


class InvalidAccessTokenError(Exception):
    pass


def hash_password(password: str) -> str:
    """Хеширует пароль с помощью Argon2id по RFC 9106."""
    algorithm = Argon2id(
        salt=token_bytes(16),
        length=32,
        iterations=3,
        lanes=4,
        memory_cost=64 * 1024,
    )
    return algorithm.derive_phc_encoded(password.encode("utf-8"))


def verify_password(password: str, password_hash: str) -> bool:
    """Проверяет пароль по сохранённому хешу."""
    try:
        Argon2id.verify_phc_encoded(password.encode("utf-8"), password_hash)
    except InvalidKey:
        return False
    return True


def create_access_token(
    user_id: int, session_version: int, secret: SecretStr
) -> str:
    """Подписывает JWT с ID пользователя и версией сессии."""
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": str(user_id),
            "iat": now,
            "exp": now + timedelta(seconds=ACCESS_TOKEN_TTL_SECONDS),
            "jti": token_hex(16),
            "token_type": "access",
            "session_version": session_version,
        },
        secret.get_secret_value(),
        algorithm=_JWT_ALGORITHM,
    )


def decode_access_token(token: str, secret: SecretStr) -> tuple[int, int]:
    """Проверяет JWT и возвращает ID пользователя и версию сессии."""
    try:
        claims = jwt.decode(
            token,
            secret.get_secret_value(),
            algorithms=[_JWT_ALGORITHM],
            options={
                "require": [
                    "sub", "iat", "exp", "token_type", "session_version",
                ]
            },
        )
        user_id = int(claims["sub"])
    except (InvalidTokenError, TypeError, ValueError, OverflowError) as exc:
        raise InvalidAccessTokenError from exc

    session_version = claims["session_version"]
    if (
        claims["token_type"] != "access"
        or not 1 <= user_id <= 2**63 - 1
        or type(session_version) is not int
        or session_version < 1
    ):
        raise InvalidAccessTokenError
    return user_id, session_version
