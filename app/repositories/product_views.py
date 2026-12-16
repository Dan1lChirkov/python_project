from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import RowMapping, Select, func, literal, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Product, ProductView
from app.models.types import UTCDateTime
from app.repositories.products import active_product_id
from app.schemas.pagination import Pagination


async def upsert(
    session: AsyncSession, user_id: int, product_id: int, viewed_at: datetime
) -> ProductView | None:
    """Сохраняет самое позднее время просмотра доступного товара."""
    source = active_product_id(product_id).add_columns(
        literal(user_id), literal(viewed_at, type_=UTCDateTime())
    )
    statement = insert(ProductView).from_select(
        ["product_id", "user_id", "viewed_at"], source
    )
    # Запоздавший запрос не должен менять время просмотра на более раннее.
    latest = func.max(ProductView.viewed_at, statement.excluded.viewed_at)
    statement = statement.on_conflict_do_update(
        index_elements=[ProductView.user_id, ProductView.product_id],
        set_={"viewed_at": latest},
    ).returning(ProductView)
    return await session.scalar(statement)


def view_history_query(user_id: int) -> Select:
    """Строит запрос истории просмотров от новых к старым."""
    return (
        select(
            ProductView.product_id, ProductView.viewed_at, Product.category_id
        )
        .join(ProductView.product)
        .where(ProductView.user_id == user_id)
        .order_by(ProductView.viewed_at.desc(), ProductView.product_id.desc())
    )


async def list_history(
    session: AsyncSession, user_id: int, pagination: Pagination
) -> Sequence[RowMapping]:
    """Выбирает страницу истории с текущими данными товаров."""
    statement = (
        view_history_query(user_id)
        .add_columns(
            Product.name.label("product_name"),
            Product.price,
            Product.is_active,
        )
        .limit(pagination.limit)
        .offset(pagination.offset)
    )
    return (await session.execute(statement)).mappings().all()
