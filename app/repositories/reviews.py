from collections.abc import Sequence
from sqlite3 import SQLITE_CONSTRAINT_UNIQUE

from sqlalchemy import insert, literal, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Review
from app.repositories.products import active_product_id
from app.schemas.pagination import Pagination


class DuplicateReviewError(Exception):
    pass


async def list_reviews(
    session: AsyncSession, product_id: int, pagination: Pagination
) -> Sequence[Review]:
    """Выбирает отзывы о доступном товаре, начиная с последних."""
    active_product = active_product_id(product_id).scalar_subquery()
    statement = (
        select(Review)
        .where(Review.product_id == active_product)
        .order_by(Review.created_at.desc(), Review.id.desc())
        .limit(pagination.limit)
        .offset(pagination.offset)
    )
    return (await session.scalars(statement)).all()


async def create(
    session: AsyncSession,
    product_id: int,
    user_id: int,
    rating: int,
    text: str,
) -> Review | None:
    """Добавляет отзыв, проверяя доступность товара в том же запросе."""
    source = active_product_id(product_id).add_columns(
        literal(user_id), literal(rating), literal(text)
    )
    statement = (
        insert(Review)
        .from_select(["product_id", "user_id", "rating", "text"], source)
        .returning(Review)
    )
    try:
        return await session.scalar(statement)
    except IntegrityError as exc:
        code = getattr(exc.orig, "sqlite_errorcode", None)
        if code == SQLITE_CONSTRAINT_UNIQUE:
            raise DuplicateReviewError from exc
        raise
