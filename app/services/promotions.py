from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import transaction
from app.models import Promotion
from app.repositories import promotions
from app.schemas.promotions import (
    PromotionCreate,
    PromotionFilters,
    PromotionUpdate,
)
from app.services.errors import ResourceNotFoundError


class InvalidPromotionPeriodError(Exception):
    pass


async def list_promotions(
    session: AsyncSession, filters: PromotionFilters
) -> Sequence[Promotion]:
    """Возвращает акции с учётом времени показа и выбранного фильтра."""
    active_at = None if filters.include_inactive else datetime.now(UTC)
    return await promotions.list_promotions(session, filters, active_at)


async def create_promotion(
    session: AsyncSession, payload: PromotionCreate
) -> Promotion:
    """Сохраняет новую акцию с заданным периодом показа."""
    async with transaction(session):
        return await promotions.create(session, payload)


async def update_promotion(
    session: AsyncSession, promotion_id: int, changes: PromotionUpdate
) -> Promotion:
    """Изменяет акцию, если итоговый период показа корректен."""
    try:
        async with transaction(session):
            promotion = await promotions.update_by_id(
                session, promotion_id, changes
            )
            if promotion is None:
                raise ResourceNotFoundError("Promotion not found")
            return promotion
    except promotions.PeriodConstraintError as exc:
        raise InvalidPromotionPeriodError from exc


async def delete_promotion(session: AsyncSession, promotion_id: int) -> None:
    """Удаляет акцию или сообщает, что она не найдена."""
    async with transaction(session):
        if not await promotions.delete_by_id(session, promotion_id):
            raise ResourceNotFoundError("Promotion not found")
