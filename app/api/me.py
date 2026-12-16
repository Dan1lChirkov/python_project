from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user, get_session
from app.api.errors import ACCESS_ERRORS
from app.models import User
from app.schemas.auth import ChangePasswordRequest, UserResponse
from app.schemas.pagination import Pagination
from app.schemas.products import CatalogProduct, ViewHistoryItem
from app.services import product_views, recommendations
from app.services.auth import (
    IncorrectCurrentPasswordError,
    PasswordChangeConflictError,
    change_password,
)

router = APIRouter(
    tags=["profile"],
    responses=ACCESS_ERRORS,
)


@router.get(
    "/me",
    response_model=UserResponse,
    description="Возвращает профиль текущего пользователя.",
)
async def get_profile(
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    """Возвращает профиль текущего пользователя."""
    return user


@router.get(
    "/me/view-history",
    response_model=list[ViewHistoryItem],
    description="Возвращает историю просмотров от новых к старым.",
)
async def list_view_history(
    pagination: Annotated[Pagination, Query()],
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[ViewHistoryItem]:
    """Показывает историю просмотров текущего пользователя."""
    return await product_views.list_view_history(session, user.id, pagination)


@router.get(
    "/me/recommendations",
    response_model=list[CatalogProduct],
    description=(
        "Подбирает товары, которые пользователь ещё не смотрел. "
        "Учитывает категории недавних просмотров и рейтинг товаров."
    ),
)
async def list_recommendations(
    pagination: Annotated[Pagination, Query()],
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[CatalogProduct]:
    """Возвращает персональную подборку товаров."""
    return await recommendations.list_recommendations(
        session, user.id, pagination
    )


@router.patch(
    "/me/password",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    description="Меняет пароль и отзывает все ранее выданные токены.",
    responses={
        status.HTTP_400_BAD_REQUEST: {
            "description": "Текущий пароль указан неверно"
        },
        status.HTTP_409_CONFLICT: {
            "description": "Сессия изменилась во время смены пароля"
        },
    },
)
async def patch_password(
    payload: ChangePasswordRequest,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Меняет пароль и отзывает ранее выданные токены."""
    try:
        await change_password(session, user, payload)
    except IncorrectCurrentPasswordError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Incorrect current password",
        ) from exc
    except PasswordChangeConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Session changed during password change",
        ) from exc
