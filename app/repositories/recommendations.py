from collections.abc import Sequence

from sqlalchemy import RowMapping, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Product, ProductView
from app.repositories.product_views import view_history_query
from app.repositories.products import CATALOG_QUERY
from app.schemas.pagination import Pagination


async def list_unseen(
    session: AsyncSession,
    user_id: int,
    pagination: Pagination,
    recent_limit: int,
) -> Sequence[RowMapping]:
    """Выбирает новые для пользователя товары по интересам и рейтингу."""
    recent = view_history_query(user_id).limit(recent_limit).subquery()
    preferences = (
        select(recent.c.category_id, func.count().label("view_count"))
        .group_by(recent.c.category_id)
        .subquery()
    )

    # Исключаем все просмотренные товары, даже если их смотрели давно.
    viewed_ids = select(ProductView.product_id).where(
        ProductView.user_id == user_id
    )
    candidates = CATALOG_QUERY.where(Product.id.not_in(viewed_ids)).subquery()
    statement = (
        select(candidates)
        .outerjoin(
            preferences, preferences.c.category_id == candidates.c.category_id
        )
        .order_by(
            preferences.c.view_count.desc().nulls_last(),
            candidates.c.rating.desc().nulls_last(),
            candidates.c.id,
        )
        .limit(pagination.limit)
        .offset(pagination.offset)
    )
    return (await session.execute(statement)).mappings().all()
