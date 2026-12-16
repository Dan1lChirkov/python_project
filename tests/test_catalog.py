import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PRODUCTS = "/api/v1/products"


@pytest.fixture
def catalog(database_path: Path) -> None:
    """Готовит каталог с разными ценами, рейтингами и доступностью."""
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executemany(
            "INSERT INTO users "
            "(id, login, first_name, last_name, password_hash) "
            "VALUES (?, ?, 'Имя', 'Фамилия', 'fixture')",
            [(1, "reader"), (2, "buyer"), (3, "author")],
        )
        db.executemany(
            "INSERT INTO categories (id, name) VALUES (?, ?)",
            [(1, "Книги"), (2, "Канцтовары")],
        )
        db.executemany(
            "INSERT INTO products "
            "(id, name, category_id, price, is_active, description) "
            "VALUES (?, ?, ?, ?, ?, 'Описание')",
            [
                (1, "Пособие", 1, 0, True),
                (2, "Справочник", 1, 500, True),
                (3, "Альбом", 2, 500, True),
                (4, "Учебник", 1, 600, True),
                (5, "Блокнот", 2, 200, False),
            ],
        )
        db.executemany(
            "INSERT INTO reviews (product_id, user_id, rating, text) "
            "VALUES (?, ?, ?, 'Отзыв')",
            [(2, 1, 4), (2, 2, 5), (3, 1, 1), (3, 2, 5), (4, 1, 5), (5, 1, 5)],
        )


def test_empty_catalog(client: TestClient) -> None:
    """Пустой каталог возвращает пустой список."""
    response = client.get(PRODUCTS)
    assert response.status_code == 200 and response.json() == []


@pytest.mark.usefixtures("catalog")
def test_public_catalog_and_details_share_live_ratings(
    client: TestClient, database_path: Path
) -> None:
    """В каталоге и карточке товара отображается один и тот же рейтинг."""
    response = client.get(PRODUCTS)
    assert response.status_code == 200
    items = response.json()
    assert [(item["id"], item["rating"]) for item in items] == [
        (1, None), (2, 4.5), (3, 3.0), (4, 5.0),
    ]
    assert items[1] == {
        "id": 2,
        "name": "Справочник",
        "description": "Описание",
        "category_id": 1,
        "price": 500,
        "is_active": True,
        "rating": 4.5,
    }
    for item in items:
        detail = client.get(f"{PRODUCTS}/{item['id']}")
        assert detail.status_code == 200 and detail.json() == item

    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute(
            "INSERT INTO reviews (product_id, user_id, rating, text) "
            "VALUES (2, 3, 3, 'Новый отзыв')"
        )
    assert client.get(f"{PRODUCTS}/2").json()["rating"] == 4.0
    assert client.get(PRODUCTS).json()[1]["rating"] == 4.0


@pytest.mark.usefixtures("catalog")
@pytest.mark.parametrize(
    ("params", "expected_ids"),
    [
        ({"category_id": 1}, [1, 2, 4]),
        ({"category_id": 999}, []),
        ({"max_price": 0}, [1]),
        ({"min_price": 500}, [2, 3, 4]),
        ({"min_price": 500, "max_price": 500}, [2, 3]),
        ({"limit": 1, "offset": 0}, [1]),
        ({"limit": 100, "offset": 2**63 - 1}, []),
        ({"min_rating": 1}, [2, 3, 4]),
        ({"min_rating": 4.5}, [2, 4]),
        ({"min_rating": 5}, [4]),
        ({"category_id": 2, "min_rating": 4}, []),
        ({"min_rating": 4, "offset": 1, "limit": 1}, [4]),
        (
            {
                "category_id": 1,
                "min_price": 0,
                "max_price": 500,
                "min_rating": 4,
            },
            [2],
        ),
    ],
)
def test_catalog_filters(
    client: TestClient, params: dict, expected_ids: list[int]
) -> None:
    """Фильтры каталога учитывают граничные значения."""
    response = client.get(PRODUCTS, params=params)
    assert response.status_code == 200
    assert [item["id"] for item in response.json()] == expected_ids


def test_catalog_pages_are_stable(
    client: TestClient, database_path: Path
) -> None:
    """При переходе между страницами порядок товаров сохраняется."""
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute("INSERT INTO categories (id, name) VALUES (1, 'Книги')")
        db.executemany(
            "INSERT INTO products (id, category_id, name, description, price) "
            "VALUES (?, 1, 'Книга', 'Описание', 100)",
            [(i,) for i in range(22, 0, -1)],
        )

    first = client.get(PRODUCTS)
    last = client.get(PRODUCTS, params={"offset": 20, "limit": 100})
    assert first.status_code == last.status_code == 200
    assert [item["id"] for item in first.json()] == list(range(1, 21))
    assert [item["id"] for item in last.json()] == [21, 22]
    beyond = client.get(PRODUCTS, params={"offset": 22})
    assert beyond.status_code == 200 and beyond.json() == []


@pytest.mark.parametrize(
    "params",
    [
        {"category_id": 0},
        {"category_id": 2**63},
        {"min_price": -1},
        {"min_price": 2**63},
        {"max_price": -1},
        {"max_price": "1.25"},
        {"max_price": 2**63},
        {"min_rating": 0},
        {"min_rating": "5.1"},
        {"min_rating": "nan"},
        {"min_rating": "inf"},
        {"rating": 5},
        {"limit": 0},
        {"limit": 101},
        {"limit": "1.5"},
        {"offset": -1},
        {"offset": "abc"},
        {"offset": 2**63},
    ],
)
def test_invalid_catalog_query(client: TestClient, params: dict) -> None:
    """API указывает на ошибочный параметр каталога."""
    response = client.get(PRODUCTS, params=params)
    assert response.status_code == 422
    [parameter] = params
    assert response.json()["detail"][0]["loc"] == ["query", parameter]


def test_catalog_rejects_reversed_price_range(client: TestClient) -> None:
    """Минимальная цена не может превышать максимальную."""
    response = client.get(PRODUCTS, params={"min_price": 1, "max_price": 0})
    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["loc"] == ["query"]
    assert "min_price must not exceed max_price" in error["msg"]


@pytest.mark.usefixtures("catalog")
@pytest.mark.parametrize(
    ("product_id", "status_code"),
    [
        (5, 404), (999, 404), (2**63 - 1, 404),
        (0, 422), (2**63, 422), ("abc", 422),
    ],
)
def test_unavailable_or_invalid_product(
    client: TestClient, product_id: int | str, status_code: int
) -> None:
    """API различает недоступный товар и неверный формат ID."""
    response = client.get(f"{PRODUCTS}/{product_id}")
    assert response.status_code == status_code
    if status_code == 404:
        assert response.json() == {"detail": "Product not found"}


def test_openapi_documents_public_catalog(client: TestClient) -> None:
    """Проверяет описание публичного каталога в OpenAPI."""
    document = client.get("/openapi.json").json()
    listing = document["paths"][PRODUCTS]["get"]
    detail = document["paths"][PRODUCTS + "/{id}"]["get"]
    assert not listing.get("security") and not detail.get("security")
    assert set(listing["responses"]) == {"200", "422"}
    assert set(detail["responses"]) == {"200", "404", "422"}
    assert {param["name"] for param in listing["parameters"]} == {
        "category_id",
        "min_price",
        "max_price",
        "min_rating",
        "limit",
        "offset",
    }
    product_schema = document["components"]["schemas"]["CatalogProduct"]
    assert "rating" in product_schema["required"]
