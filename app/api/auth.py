from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_jwt_secret, get_redis, get_session
from app.models import User
from app.schemas.auth import (
    LoginRequest,
    RefreshRequest,
    TokenPair,
    UserRegistration,
    UserResponse,
)
from app.services.auth import (
    InvalidCredentialsError,
    InvalidRefreshTokenError,
    LoginAlreadyExistsError,
    login_user,
    refresh_tokens,
    register_user,
)

router = APIRouter(prefix="/auth", tags=["auth"])

TOKEN_ERRORS = {
    status.HTTP_503_SERVICE_UNAVAILABLE: {
        "description": "Хранилище сессий недоступно"
    }
}


@router.post(
    "/register",
    response_model=UserResponse,
    description="Создаёт учётную запись с ролью `user`.",
    status_code=status.HTTP_201_CREATED,
    responses={status.HTTP_409_CONFLICT: {"description": "Логин уже занят"}},
)
async def register(
    payload: UserRegistration,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> User:
    """Регистрирует пользователя и возвращает его профиль."""
    try:
        return await register_user(session, payload)
    except LoginAlreadyExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Login already exists"
        ) from exc


@router.post(
    "/login",
    response_model=TokenPair,
    description=(
        "После проверки логина и пароля выдаёт токены доступа и обновления."
    ),
    responses={
        status.HTTP_401_UNAUTHORIZED: {
            "description": "Неверный логин или пароль"
        },
        **TOKEN_ERRORS,
    },
)
async def login(
    payload: LoginRequest,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
    redis: Annotated[Redis, Depends(get_redis)],
    jwt_secret: Annotated[SecretStr, Depends(get_jwt_secret)],
) -> TokenPair:
    """Выдаёт пару токенов по логину и паролю."""
    try:
        tokens = await login_user(session, redis, payload, jwt_secret)
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid login or password",
        ) from exc
    response.headers["Cache-Control"] = "no-store"
    return tokens


@router.post(
    "/refresh",
    response_model=TokenPair,
    description="Выдаёт новую пару токенов по одноразовому токену обновления.",
    responses={
        status.HTTP_401_UNAUTHORIZED: {
            "description": "Токен обновления недействителен или просрочен"
        },
        **TOKEN_ERRORS,
    },
)
async def refresh(
    payload: RefreshRequest,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
    redis: Annotated[Redis, Depends(get_redis)],
    jwt_secret: Annotated[SecretStr, Depends(get_jwt_secret)],
) -> TokenPair:
    """Обменивает одноразовый токен обновления на новую пару токенов."""
    try:
        tokens = await refresh_tokens(
            session, redis, payload.refresh_token, jwt_secret
        )
    except InvalidRefreshTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
        ) from exc
    response.headers["Cache-Control"] = "no-store"
    return tokens
