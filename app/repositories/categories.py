from collections.abc import Sequence
from sqlite3 import SQLITE_CONSTRAINT_UNIQUE

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Category


class DuplicateNameError(Exception):
    pass


async def list_categories(
    session: AsyncSession, limit: int, offset: int
) -> Sequence[Category]:
    """Выбирает страницу категорий по возрастанию ID."""
    statement = (
        select(Category).order_by(Category.id).limit(limit).offset(offset)
    )
    return (await session.scalars(statement)).all()


async def get(session: AsyncSession, category_id: int) -> Category | None:
    """Ищет категорию по ID."""
    return await session.get(Category, category_id)


async def save(session: AsyncSession, category: Category) -> None:
    """Сохраняет категорию и проверяет уникальность названия."""
    session.add(category)
    try:
        await session.flush()
    except IntegrityError as exc:
        code = getattr(exc.orig, "sqlite_errorcode", None)
        if code == SQLITE_CONSTRAINT_UNIQUE:
            raise DuplicateNameError from exc
        raise
