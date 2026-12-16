from sqlalchemy import select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User


async def create(
    session: AsyncSession,
    *,
    first_name: str,
    last_name: str,
    login: str,
    password_hash: str,
) -> User | None:
    """Создаёт пользователя или возвращает None, если логин занят."""
    statement = (
        insert(User)
        .values(
            first_name=first_name,
            last_name=last_name,
            login=login,
            password_hash=password_hash,
        )
        .on_conflict_do_nothing(index_elements=[User.login])
        .returning(User)
    )
    return await session.scalar(statement)


async def get_by_login(session: AsyncSession, login: str) -> User | None:
    """Ищет пользователя по логину."""
    return await session.scalar(select(User).where(User.login == login))


async def get_by_session(
    session: AsyncSession, user_id: int, session_version: int
) -> User | None:
    """Ищет пользователя по ID и версии сессии."""
    return await session.scalar(
        select(User).where(
            User.id == user_id, User.session_version == session_version
        )
    )


async def update_password(
    session: AsyncSession,
    user_id: int,
    session_version: int,
    password_hash: str,
) -> bool:
    """Меняет хеш пароля, если версия сессии ещё актуальна."""
    statement = (
        update(User)
        .where(User.id == user_id, User.session_version == session_version)
        .values(
            password_hash=password_hash,
            session_version=User.session_version + 1,
        )
        .returning(User.id)
    )
    return await session.scalar(statement) is not None
