from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import transaction
from app.models import Category
from app.repositories import categories
from app.services.errors import ResourceNotFoundError


class CategoryNameConflictError(Exception):
    pass


async def list_categories(
    session: AsyncSession, limit: int, offset: int
) -> Sequence[Category]:
    """Возвращает категории для запрошенной страницы."""
    return await categories.list_categories(session, limit, offset)


async def create_category(session: AsyncSession, name: str) -> Category:
    """Добавляет категорию с уникальным названием."""
    async with transaction(session):
        category = Category(name=name)
        await _save_category(session, category)
    return category


async def rename_category(
    session: AsyncSession, category_id: int, name: str
) -> Category:
    """Находит категорию и меняет её название."""
    async with transaction(session):
        category = await categories.get(session, category_id)
        if category is None:
            raise ResourceNotFoundError("Category not found")
        category.name = name
        await _save_category(session, category)
    return category


async def _save_category(session: AsyncSession, category: Category) -> None:
    """Сохраняет категорию и сообщает, если название занято."""
    try:
        await categories.save(session, category)
    except categories.DuplicateNameError as exc:
        raise CategoryNameConflictError from exc
