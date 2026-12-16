from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Promotion
from app.schemas.pagination import Pagination
from app.schemas.promotions import PromotionCreate, PromotionUpdate


class PeriodConstraintError(Exception):
    pass


async def list_promotions(
    session: AsyncSession, pagination: Pagination, active_at: datetime | None
) -> Sequence[Promotion]:
    """Выбирает все акции или только действующие на указанный момент."""
    statement = select(Promotion)
    if active_at is not None:
        statement = statement.where(
            Promotion.starts_at <= active_at, Promotion.ends_at > active_at
        )
    statement = (
        statement.order_by(Promotion.starts_at.desc(), Promotion.id.desc())
        .limit(pagination.limit)
        .offset(pagination.offset)
    )
    return (await session.scalars(statement)).all()


async def create(session: AsyncSession, payload: PromotionCreate) -> Promotion:
    """Записывает акцию и возвращает её вместе с ID."""
    statement = (
        insert(Promotion).values(**payload.model_dump()).returning(Promotion)
    )
    return (await session.scalars(statement)).one()


async def update_by_id(
    session: AsyncSession, promotion_id: int, changes: PromotionUpdate
) -> Promotion | None:
    """Обновляет акцию и проверяет период с учётом сохранённых дат."""
    statement = (
        update(Promotion)
        .where(Promotion.id == promotion_id)
        .values(**changes)
        .returning(Promotion)
    )
    try:
        return await session.scalar(statement)
    except IntegrityError as exc:
        # При изменении одной даты база сверяет её со второй.
        if "ck_promotions_period" in str(exc.orig):
            raise PeriodConstraintError from exc
        raise


async def delete_by_id(session: AsyncSession, promotion_id: int) -> bool:
    """Удаляет акцию и сообщает, была ли она найдена."""
    statement = (
        delete(Promotion)
        .where(Promotion.id == promotion_id)
        .returning(Promotion.id)
    )
    return await session.scalar(statement) is not None
