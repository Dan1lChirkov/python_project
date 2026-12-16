from collections.abc import Sequence
from sqlite3 import SQLITE_CONSTRAINT_FOREIGNKEY

from sqlalchemy import (
    Insert,
    Result,
    RowMapping,
    Select,
    Update,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Product, Review
from app.schemas.products import ProductCreate, ProductFilters, ProductUpdate

_RATING = func.avg(Review.rating).label("rating")
CATALOG_QUERY = (
    select(
        Product.id,
        Product.name,
        Product.description,
        Product.category_id,
        Product.price,
        Product.is_active,
        _RATING,
    )
    .outerjoin(Product.reviews)
    .where(Product.is_active.is_(True))
    .group_by(Product.id)
)


class MissingCategoryError(Exception):
    pass


def active_product_id(product_id: int) -> Select[tuple[int]]:
    """Выбирает ID товара, только если он есть в продаже."""
    return select(Product.id).where(
        Product.id == product_id, Product.is_active.is_(True)
    )


async def is_active(session: AsyncSession, product_id: int) -> bool:
    """Проверяет, доступен ли товар для покупки."""
    return await session.scalar(active_product_id(product_id)) is not None


async def list_products(
    session: AsyncSession, filters: ProductFilters
) -> Sequence[RowMapping]:
    """Выбирает товары по фильтрам с учётом среднего рейтинга."""
    statement = CATALOG_QUERY
    if filters.category_id is not None:
        statement = statement.where(Product.category_id == filters.category_id)
    if filters.min_price is not None:
        statement = statement.where(Product.price >= filters.min_price)
    if filters.max_price is not None:
        statement = statement.where(Product.price <= filters.max_price)
    if filters.min_rating is not None:
        # Сравниваем с порогом среднюю оценку по всем отзывам.
        statement = statement.having(_RATING >= filters.min_rating)

    statement = (
        statement.order_by(Product.id)
        .limit(filters.limit)
        .offset(filters.offset)
    )
    return (await session.execute(statement)).mappings().all()


async def get(session: AsyncSession, product_id: int) -> RowMapping | None:
    """Ищет доступный товар по ID и возвращает его вместе с рейтингом."""
    statement = CATALOG_QUERY.where(Product.id == product_id)
    result = await session.execute(statement)
    return result.mappings().one_or_none()


async def create(session: AsyncSession, payload: ProductCreate) -> Product:
    """Добавляет товар и возвращает созданную запись."""
    statement = insert(Product).values(**payload.model_dump())
    return (await _write(session, statement)).scalar_one()


async def update_active(
    session: AsyncSession, product_id: int, changes: ProductUpdate
) -> Product | None:
    """Изменяет товар, если он ещё в продаже."""
    statement = (
        update(Product)
        .where(Product.id == product_id, Product.is_active.is_(True))
        .values(**changes)
    )
    return (await _write(session, statement)).scalar_one_or_none()


async def deactivate(session: AsyncSession, product_id: int) -> bool:
    """Снимает товар с продажи и сообщает, найден ли он."""
    statement = (
        update(Product)
        .where(Product.id == product_id)
        .values(is_active=False)
        .returning(Product.id)
    )
    return await session.scalar(statement) is not None


async def _write(
    session: AsyncSession, statement: Insert | Update
) -> Result[tuple[Product]]:
    """Сохраняет товар и сообщает, если категория не существует."""
    try:
        return await session.execute(statement.returning(Product))
    except IntegrityError as exc:
        # У товара только один внешний ключ — на категорию.
        code = getattr(exc.orig, "sqlite_errorcode", None)
        if code == SQLITE_CONSTRAINT_FOREIGNKEY:
            raise MissingCategoryError from exc
        raise
