import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Category
from app.repositories import categories, products
from app.schemas.products import ProductCreate


@pytest.mark.anyio
async def test_catalog_writes_share_one_transaction(
    session: AsyncSession,
) -> None:
    """Откат одной транзакции отменяет создание категории и товара."""
    category = Category(name="Книги")
    await categories.save(session, category)
    category_id = category.id
    product = await products.create(
        session,
        ProductCreate(
            name="Python",
            category_id=category_id,
            description="Учебник",
            price=12500,
        ),
    )
    product_id = product.id
    row = await products.get(session, product_id)
    assert row is not None and row["category_id"] == category_id

    await session.rollback()
    assert await categories.get(session, category_id) is None
    assert await products.get(session, product_id) is None
