from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories import recommendations
from app.schemas.pagination import Pagination
from app.schemas.products import CatalogProduct

RECENT_PRODUCT_LIMIT = 20


async def list_recommendations(
    session: AsyncSession, user_id: int, pagination: Pagination
) -> list[CatalogProduct]:
    """Подбирает товары по недавним просмотрам пользователя."""
    rows = await recommendations.list_unseen(
        session, user_id, pagination, recent_limit=RECENT_PRODUCT_LIMIT
    )
    return [CatalogProduct.model_validate(row) for row in rows]
