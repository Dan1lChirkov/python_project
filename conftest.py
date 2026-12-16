import os
import subprocess
import sys
from asyncio import Barrier, timeout
from pathlib import Path
from secrets import token_urlsafe
from shutil import copyfile
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from redis.exceptions import ConnectionError as RedisConnectionError

from app.core.config import Settings
from app.main import create_app


class RedisStub:
    def __init__(self) -> None:
        """Создаёт пустое хранилище сессий с управляемым временем."""
        self.now = 0
        self.sessions: dict[str, tuple[bytes, int]] = {}
        self.read_barrier: Barrier | None = None
        self.fail_rotation = False

    def get(self, key: str) -> bytes | None:
        """Возвращает данные сессии, если срок её действия не истёк."""
        record = self.sessions.get(key)
        if record is None or record[1] <= self.now:
            return None
        return record[0]

    async def execute(
        self, command: str, *args: Any, keys: list[str] | None = None
    ) -> bytes | int | None:
        """Имитирует запись, чтение и атомарную замену сессии в Redis."""
        if command == "SET":
            key, value, expiry, ttl = args
            assert expiry == "EX"
            self.sessions[key] = value.encode(), self.now + ttl
            return True
        if command == "GET":
            (key,) = args
            assert keys == [key]
            value = self.get(key)
            if self.read_barrier is not None:
                async with timeout(5):
                    await self.read_barrier.wait()
            return value

        assert command == "EVAL"
        _, key_count, old_key, new_key, expected, ttl = args
        assert key_count == 2
        if self.fail_rotation:
            raise RedisConnectionError("rotation unavailable")
        if self.get(old_key) != expected or self.get(new_key) is not None:
            return 0
        self.sessions[new_key] = expected, self.now + ttl
        del self.sessions[old_key]
        return 1


@pytest.fixture(scope="session")
def migrated_database(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Применяет миграции к пустой тестовой базе один раз за прогон."""
    database_path = tmp_path_factory.mktemp("schema") / "shop.sqlite3"
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=Path(__file__).resolve().parent,
        env={**os.environ, "SHOP_DATABASE_PATH": str(database_path)},
        check=True,
        timeout=15,
    )
    return database_path


@pytest.fixture
def database_path(migrated_database: Path, tmp_path: Path) -> Path:
    """Создаёт для теста отдельную копию базы с миграциями."""
    return copyfile(migrated_database, tmp_path / "shop.sqlite3")


@pytest.fixture
def anyio_backend() -> str:
    """Выбирает asyncio для асинхронных тестов."""
    return "asyncio"


@pytest.fixture
def jwt_secret() -> SecretStr:
    """Создаёт случайный секрет для подписи тестовых токенов."""
    return SecretStr(token_urlsafe(32))


@pytest.fixture
def redis_sessions() -> RedisStub:
    """Создаёт отдельное хранилище сессий для теста."""
    return RedisStub()


@pytest.fixture
def redis_command(redis_sessions: RedisStub) -> AsyncMock:
    """Записывает вызовы Redis и передаёт их тестовому хранилищу."""
    return AsyncMock(side_effect=redis_sessions.execute)


@pytest.fixture
def shop_app(database_path: Path, jwt_secret: SecretStr) -> FastAPI:
    """Создаёт приложение с тестовой базой и секретом для JWT."""
    config = Settings(
        database_path=database_path,
        jwt_secret=jwt_secret,
        redis_url=SecretStr("redis://127.0.0.1:6379/0"),
    )
    return create_app(config)
