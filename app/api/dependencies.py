from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import InvalidAccessTokenError
from app.models import User
from app.services.auth import authenticate_access_token

bearer = HTTPBearer(auto_error=False, bearerFormat="JWT")


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Открывает сессию базы на время запроса."""
    session_factory: async_sessionmaker[AsyncSession] = (
        request.app.state.session_factory
    )
    async with session_factory() as session:
        yield session


async def get_redis(request: Request) -> Redis:
    """Возвращает клиент Redis из состояния приложения."""
    return request.app.state.redis


async def get_jwt_secret(request: Request) -> SecretStr:
    """Возвращает секрет для подписи и проверки JWT."""
    return request.app.state.jwt_secret


async def get_current_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer)
    ],
    session: Annotated[AsyncSession, Depends(get_session)],
    jwt_secret: Annotated[SecretStr, Depends(get_jwt_secret)],
) -> User:
    """Определяет пользователя по токену доступа."""
    try:
        if credentials is None:
            raise InvalidAccessTokenError
        return await authenticate_access_token(
            session, credentials.credentials, jwt_secret
        )
    except InvalidAccessTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing access token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


async def require_admin(
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    """Проверяет права администратора."""
    if user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator role required",
        )
    return user
