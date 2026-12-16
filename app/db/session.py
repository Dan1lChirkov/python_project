from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from sqlalchemy import URL, event
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    create_async_engine,
)
from sqlalchemy.pool import ConnectionPoolEntry


def sqlite_url(database_path: Path) -> URL:
    """Формирует адрес подключения к файлу SQLite."""
    return URL.create("sqlite+aiosqlite", database=str(database_path))


def enable_foreign_keys(
    connection: DBAPIConnection, _: ConnectionPoolEntry
) -> None:
    """Включает проверку внешних ключей для нового соединения SQLite."""
    cursor = connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys = ON")
    finally:
        cursor.close()


def create_database_engine(database_path: Path) -> AsyncEngine:
    """Создаёт асинхронный движок SQLite с проверкой внешних ключей."""
    engine = create_async_engine(
        sqlite_url(database_path), hide_parameters=True
    )
    event.listen(engine.sync_engine, "connect", enable_foreign_keys)
    return engine


@asynccontextmanager
async def transaction(session: AsyncSession) -> AsyncIterator[None]:
    """Фиксирует текущую транзакцию или откатывает её при ошибке."""
    try:
        yield
        await session.commit()
    except BaseException:
        await session.rollback()
        raise
