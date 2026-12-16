from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import transaction
from app.models import Product
from app.repositories import products
from app.schemas.products import (
    CatalogProduct,
    ProductCreate,
    ProductFilters,
    ProductUpdate,
)
from app.services.errors import ResourceNotFoundError


async def list_products(
    session: AsyncSession, filters: ProductFilters
) -> list[CatalogProduct]:
    """Формирует страницу каталога по заданным фильтрам."""
    rows = await products.list_products(session, filters)
    return [CatalogProduct.model_validate(row) for row in rows]


async def get_product(
    session: AsyncSession, product_id: int
) -> CatalogProduct:
    """Возвращает карточку товара или сообщает, что он недоступен."""
    row = await products.get(session, product_id)
    if row is None:
        raise ResourceNotFoundError("Product not found")
    return CatalogProduct.model_validate(row)


async def create_product(
    session: AsyncSession, payload: ProductCreate
) -> Product:
    """Добавляет товар в существующую категорию."""
    try:
        async with transaction(session):
            return await products.create(session, payload)
    except products.MissingCategoryError as exc:
        raise ResourceNotFoundError("Category not found") from exc


async def update_product(
    session: AsyncSession, product_id: int, changes: ProductUpdate
) -> Product:
    """Меняет указанные поля доступного товара."""
    try:
        async with transaction(session):
            product = await products.update_active(
                session, product_id, changes
            )
            if product is None:
                raise ResourceNotFoundError("Product not found")
            return product
    except products.MissingCategoryError as exc:
        raise ResourceNotFoundError("Category not found") from exc


async def deactivate_product(session: AsyncSession, product_id: int) -> None:
    """Снимает товар с продажи, сохраняя отзывы и заказы."""
    async with transaction(session):
        if not await products.deactivate(session, product_id):
            raise ResourceNotFoundError("Product not found")
