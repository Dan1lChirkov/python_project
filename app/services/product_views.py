from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import transaction
from app.models import ProductView
from app.repositories import product_views
from app.schemas.pagination import Pagination
from app.schemas.products import ViewHistoryItem
from app.services.errors import ResourceNotFoundError


async def record_product_view(
    session: AsyncSession, user_id: int, product_id: int
) -> ProductView:
    """Обновляет время просмотра товара, если он доступен."""
    async with transaction(session):
        view = await product_views.upsert(
            session, user_id, product_id, datetime.now(UTC)
        )
        if view is None:
            raise ResourceNotFoundError("Product not found")
        return view


async def list_view_history(
    session: AsyncSession, user_id: int, pagination: Pagination
) -> list[ViewHistoryItem]:
    """Возвращает историю просмотров с данными о товарах."""
    rows = await product_views.list_history(session, user_id, pagination)
    return [ViewHistoryItem.model_validate(row) for row in rows]
