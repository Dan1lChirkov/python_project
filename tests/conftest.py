import sqlite3
from collections.abc import AsyncIterator, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import create_database_engine
from app.models import Category, Product


@pytest.fixture
def products(database_path: Path) -> None:
    """Добавляет два доступных товара и один снятый с продажи."""
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executemany(
            "INSERT INTO categories (id, name) VALUES (?, ?)",
            [(1, "Книги"), (2, "Канцтовары")],
        )
        db.executemany(
            "INSERT INTO products "
            "(id, name, category_id, description, price, is_active) "
            "VALUES (?, ?, ?, 'Описание', ?, ?)",
            [
                (1, "Учебник", 1, 1500, True),
                (2, "Блокнот", 2, 200, True),
                (3, "Справочник", 1, 350, False),
            ],
        )


@pytest.fixture
def large_cart(database_path: Path, user: dict, products: None) -> None:
    """Заполняет корзину так, чтобы 22 позиции заняли две страницы."""
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executemany(
            "INSERT INTO products "
            "(id, name, category_id, description, price) "
            "VALUES (?, 'Книга', 1, 'Описание', 100)",
            [(i,) for i in range(4, 24)],
        )
        db.execute("INSERT INTO carts (user_id) VALUES (?)", (user["id"],))
        db.execute(
            "INSERT INTO cart_items (cart_id, product_id, quantity) "
            "SELECT c.id, p.id, 2 FROM carts c CROSS JOIN products p "
            "WHERE c.user_id = ? AND p.is_active = 1 ORDER BY p.id DESC",
            (user["id"],),
        )


@pytest.fixture
async def session(database_path: Path) -> AsyncIterator[AsyncSession]:
    """Открывает асинхронную сессию для работы с тестовой базой."""
    engine = create_database_engine(database_path)
    try:
        async with AsyncSession(engine) as session:
            yield session
    finally:
        await engine.dispose()


@pytest.fixture
async def db_product(session: AsyncSession) -> Product:
    """Создаёт товар и категорию в текущей транзакции."""
    product = Product(
        name="Python",
        description="Учебник",
        category=Category(name="Книги"),
        price=12500,
    )
    session.add(product)
    await session.flush()
    return product


@pytest.fixture
def client(
    shop_app: FastAPI, redis_command: AsyncMock
) -> Iterator[TestClient]:
    """Запускает тестовый HTTP-клиент с подменой команд Redis."""
    with TestClient(shop_app) as client:
        shop_app.state.redis.execute_command = redis_command
        yield client


@pytest.fixture
def account_credentials() -> dict[str, str]:
    """Возвращает логин и пароль тестового покупателя."""
    return {"login": "new.buyer", "password": " Sample-password-42 "}


@pytest.fixture
def user(
    client: TestClient, account_credentials: dict[str, str]
) -> dict[str, Any]:
    """Регистрирует покупателя через API."""
    response = client.post(
        "/api/v1/auth/register",
        json={
            "first_name": "Имя",
            "last_name": "Фамилия",
            **account_credentials,
        },
    )
    assert response.status_code == 201
    return response.json()


@pytest.fixture
def issued_tokens(
    client: TestClient,
    user: dict[str, Any],
    account_credentials: dict[str, str],
) -> dict[str, Any]:
    """Выполняет вход и возвращает пару токенов покупателя."""
    response = client.post(
        "/api/v1/auth/login",
        json={**account_credentials, "login": user["login"]},
    )
    assert response.status_code == 200
    return response.json()


@pytest.fixture
def headers(issued_tokens: dict[str, Any]) -> dict[str, str]:
    """Формирует заголовок авторизации покупателя."""
    return {"Authorization": f"Bearer {issued_tokens['access_token']}"}


def _grant_admin(database_path: Path, user_id: int) -> None:
    """Назначает пользователю роль администратора в тестовой базе."""
    with closing(sqlite3.connect(database_path)) as connection, connection:
        updated = connection.execute(
            "UPDATE users SET role = ? WHERE id = ?", ("admin", user_id)
        )
        assert updated.rowcount == 1


@pytest.fixture
def admin_headers(
    database_path: Path, user: dict[str, Any], headers: dict[str, str]
) -> dict[str, str]:
    """Назначает права администратора и возвращает заголовок доступа."""
    _grant_admin(database_path, user["id"])
    return headers


@pytest.fixture(params=["user", "admin"])
def second_buyer(
    request: pytest.FixtureRequest,
    client: TestClient,
    database_path: Path,
    user: dict[str, Any],
) -> tuple[int, dict[str, str]]:
    """Создаёт второй аккаунт с ролью покупателя или администратора."""
    credentials = {"login": "other.buyer", "password": "Other-password-42"}
    registered = client.post(
        "/api/v1/auth/register",
        json={"first_name": "Иван", "last_name": "Иванов", **credentials},
    )
    assert registered.status_code == 201
    buyer_id = registered.json()["id"]
    assert buyer_id != user["id"]
    if request.param == "admin":
        _grant_admin(database_path, buyer_id)

    login = client.post("/api/v1/auth/login", json=credentials)
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    profile = client.get("/api/v1/me", headers=headers)
    assert profile.status_code == 200
    assert profile.json()["role"] == request.param
    return buyer_id, headers
