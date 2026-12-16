from collections.abc import Sequence
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    bearer,
    get_current_user,
    get_jwt_secret,
    get_session,
    require_admin,
)
from app.api.errors import ADMIN_ERRORS
from app.models import Promotion
from app.schemas.promotions import (
    INVALID_PERIOD,
    PromotionCreate,
    PromotionFilters,
    PromotionPatch,
    PromotionResponse,
)
from app.services import promotions

router = APIRouter(prefix="/promotions", tags=["promotions"])

PromotionId = Annotated[int, Path(alias="id", ge=1, le=2**63 - 1)]
PROMOTION_ERRORS = {
    **ADMIN_ERRORS,
    status.HTTP_404_NOT_FOUND: {"description": "Акция не найдена"},
}


@router.get(
    "",
    response_model=list[PromotionResponse],
    description=(
        "Возвращает действующие акции по убыванию даты начала. "
        "Администратор может запросить все акции."
    ),
    responses=ADMIN_ERRORS,
    openapi_extra={"security": [{}]},
)
async def list_promotions(
    filters: Annotated[PromotionFilters, Query()],
    session: Annotated[AsyncSession, Depends(get_session)],
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer)
    ],
    jwt_secret: Annotated[SecretStr, Depends(get_jwt_secret)],
) -> Sequence[Promotion]:
    """Возвращает действующие акции или полный список для администратора."""
    if filters.include_inactive:
        user = await get_current_user(credentials, session, jwt_secret)
        await require_admin(user)
    return await promotions.list_promotions(session, filters)


@router.post(
    "",
    response_model=PromotionResponse,
    status_code=status.HTTP_201_CREATED,
    description="Создаёт акцию с указанным периодом показа.",
    dependencies=[Depends(require_admin)],
    responses=ADMIN_ERRORS,
)
async def create_promotion(
    payload: PromotionCreate,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Promotion:
    """Создаёт акцию с заданным периодом показа."""
    return await promotions.create_promotion(session, payload)


@router.patch(
    "/{id}",
    response_model=PromotionResponse,
    description="Обновляет только переданные поля акции.",
    dependencies=[Depends(require_admin)],
    responses=PROMOTION_ERRORS,
)
async def update_promotion(
    promotion_id: PromotionId,
    payload: PromotionPatch,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Promotion:
    """Изменяет акцию и сообщает об ошибке в датах показа."""
    try:
        return await promotions.update_promotion(
            session, promotion_id, payload
        )
    except promotions.InvalidPromotionPeriodError as exc:
        raise RequestValidationError(
            [{"loc": ("body",), "msg": INVALID_PERIOD, "type": "value_error"}]
        ) from exc


@router.delete(
    "/{id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    description="Удаляет акцию по её ID.",
    dependencies=[Depends(require_admin)],
    responses=PROMOTION_ERRORS,
)
async def delete_promotion(
    promotion_id: PromotionId,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Удаляет акцию по её ID."""
    await promotions.delete_promotion(session, promotion_id)
