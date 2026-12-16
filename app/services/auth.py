from asyncio import to_thread
from secrets import token_urlsafe

from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    ACCESS_TOKEN_TTL_SECONDS,
    InvalidAccessTokenError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.db.refresh_sessions import (
    read_refresh_session,
    rotate_refresh_session,
    store_refresh_session,
)
from app.db.session import transaction
from app.models import User
from app.repositories import users
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    TokenPair,
    UserRegistration,
)


class LoginAlreadyExistsError(Exception):
    pass


class InvalidCredentialsError(Exception):
    pass


class InvalidRefreshTokenError(Exception):
    pass


class IncorrectCurrentPasswordError(Exception):
    pass


class PasswordChangeConflictError(Exception):
    pass


async def register_user(
    session: AsyncSession, registration: UserRegistration
) -> User:
    """Регистрирует пользователя с уникальным логином и хешем пароля."""
    password_hash = await to_thread(
        hash_password, registration.password.get_secret_value()
    )
    async with transaction(session):
        user = await users.create(
            session,
            first_name=registration.first_name,
            last_name=registration.last_name,
            login=registration.login,
            password_hash=password_hash,
        )
        if user is None:
            raise LoginAlreadyExistsError
    return user


async def login_user(
    session: AsyncSession,
    redis: Redis,
    credentials: LoginRequest,
    jwt_secret: SecretStr,
) -> TokenPair:
    """Проверяет пароль, выдаёт токены и сохраняет сессию в Redis."""
    user = await users.get_by_login(session, credentials.login)
    if user is None or not await to_thread(
        verify_password,
        credentials.password.get_secret_value(),
        user.password_hash,
    ):
        raise InvalidCredentialsError

    tokens = _create_token_pair(user, jwt_secret)
    await store_refresh_session(
        redis, tokens.refresh_token, user.id, user.session_version
    )
    return tokens


async def refresh_tokens(
    session: AsyncSession,
    redis: Redis,
    refresh_token: SecretStr,
    jwt_secret: SecretStr,
) -> TokenPair:
    """Проверяет сессию и заменяет использованную пару токенов."""
    old_token = refresh_token.get_secret_value()
    stored = await read_refresh_session(redis, old_token)
    if stored is None:
        raise InvalidRefreshTokenError

    refresh_session, expected_value = stored
    user = await users.get_by_session(
        session, refresh_session.user_id, refresh_session.session_version
    )
    if user is None:
        raise InvalidRefreshTokenError

    tokens = _create_token_pair(user, jwt_secret)
    rotated = await rotate_refresh_session(
        redis, old_token, tokens.refresh_token, expected_value
    )
    if not rotated:
        raise InvalidRefreshTokenError
    return tokens


def _create_token_pair(user: User, jwt_secret: SecretStr) -> TokenPair:
    """Создаёт токены доступа и обновления для текущей версии сессии."""
    return TokenPair(
        access_token=create_access_token(
            user.id, user.session_version, jwt_secret
        ),
        refresh_token=token_urlsafe(32),
        expires_in=ACCESS_TOKEN_TTL_SECONDS,
    )


async def authenticate_access_token(
    session: AsyncSession, token: str, jwt_secret: SecretStr
) -> User:
    """Проверяет токен доступа и актуальность сессии пользователя."""
    user_id, session_version = decode_access_token(token, jwt_secret)
    user = await users.get_by_session(session, user_id, session_version)
    if user is None:
        raise InvalidAccessTokenError
    return user


async def change_password(
    session: AsyncSession, user: User, payload: ChangePasswordRequest
) -> None:
    """Проверяет старый пароль, сохраняет новый и отзывает сессии."""
    valid = await to_thread(
        verify_password,
        payload.current_password.get_secret_value(),
        user.password_hash,
    )
    if not valid:
        raise IncorrectCurrentPasswordError

    password_hash = await to_thread(
        hash_password, payload.new_password.get_secret_value()
    )
    async with transaction(session):
        updated = await users.update_password(
            session, user.id, user.session_version, password_hash
        )
        if not updated:
            raise PasswordChangeConflictError
