from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import transaction
from app.models import Review
from app.repositories import products, reviews
from app.schemas.pagination import Pagination
from app.schemas.reviews import ReviewCreate
from app.services.errors import ResourceNotFoundError


class ReviewAlreadyExistsError(Exception):
    pass


async def list_reviews(
    session: AsyncSession, product_id: int, pagination: Pagination
) -> Sequence[Review]:
    """Возвращает отзывы или сообщает, что товар недоступен."""
    rows = await reviews.list_reviews(session, product_id, pagination)
    # Если страница пуста, проверяем, доступен ли сам товар.
    if not rows and not await products.is_active(session, product_id):
        raise ResourceNotFoundError("Product not found")
    return rows


async def create_review(
    session: AsyncSession, product_id: int, user_id: int, payload: ReviewCreate
) -> Review:
    """Публикует отзыв и отклоняет повторный отзыв того же автора."""
    try:
        async with transaction(session):
            review = await reviews.create(
                session, product_id, user_id, payload.rating, payload.text
            )
            if review is None:
                raise ResourceNotFoundError("Product not found")
            return review
    except reviews.DuplicateReviewError as exc:
        raise ReviewAlreadyExistsError from exc
