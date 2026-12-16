import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

CATEGORIES = "/api/v1/categories"


def test_list_categories_is_public_and_paginated(
    client: TestClient, database_path: Path
) -> None:
    """Список категорий доступен без входа и разбит на страницы."""
    empty = client.get(CATEGORIES)
    assert empty.status_code == 200 and empty.json() == []

    rows = [
        {"id": index, "name": f"Категория {index}"}
        for index in range(1, 23)
    ]
    with closing(sqlite3.connect(database_path)) as connection, connection:
        connection.executemany(
            "INSERT INTO categories (id, name) VALUES (:id, :name)",
            reversed(rows),
        )

    assert client.get(CATEGORIES).json() == rows[:20]
    page = client.get(CATEGORIES, params={"limit": 1, "offset": 1})
    assert page.status_code == 200 and page.json() == rows[1:2]
    last = client.get(CATEGORIES, params={"limit": 100, "offset": 20})
    assert last.status_code == 200 and last.json() == rows[20:]
    beyond = client.get(CATEGORIES, params={"offset": len(rows)})
    assert beyond.status_code == 200 and beyond.json() == []


@pytest.mark.parametrize(
    "params",
    [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"offset": 2**63}],
)
def test_invalid_pagination(
    client: TestClient, params: dict[str, int]
) -> None:
    """API отклоняет неверные параметры страницы категорий."""
    response = client.get(CATEGORIES, params=params)
    assert response.status_code == 422
    [parameter] = params
    assert response.json()["detail"][0]["loc"] == ["query", parameter]


def test_admin_creates_and_renames_category(
    client: TestClient, admin_headers: dict[str, str], database_path: Path
) -> None:
    """Администратор может создать и переименовать категорию."""
    created = client.post(
        CATEGORIES, headers=admin_headers, json={"name": "  Я  "}
    )
    assert created.status_code == 201
    category = created.json()
    assert category == {"id": 1, "name": "Я"}

    item_path = f"{CATEGORIES}/{category['id']}"
    name = "К" * 100
    renamed = {"id": category["id"], "name": name}
    for _ in range(2):
        response = client.patch(
            item_path, headers=admin_headers, json={"name": f" {name} "}
        )
        assert response.status_code == 200
        assert response.json() == renamed
    assert client.get(CATEGORIES).json() == [renamed]
    with closing(sqlite3.connect(database_path)) as connection:
        rows = connection.execute("SELECT id, name FROM categories").fetchall()
    assert rows == [(category["id"], name)]


def test_conflicting_category_name_preserves_both_records(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """При конфликте имён обе категории сохраняются без изменений."""
    for name in ("Книги", "книги"):
        created = client.post(
            CATEGORIES, headers=admin_headers, json={"name": name}
        )
        assert created.status_code == 201

    duplicate = {"name": "  Книги  "}
    conflict = client.post(CATEGORIES, headers=admin_headers, json=duplicate)
    assert conflict.status_code == 409
    rename = client.patch(
        f"{CATEGORIES}/2", headers=admin_headers, json=duplicate
    )
    assert rename.status_code == 409
    assert rename.json() == conflict.json() == {
        "detail": "Category name already exists"
    }
    assert client.get(CATEGORIES).json() == [
        {"id": 1, "name": "Книги"}, {"id": 2, "name": "книги"},
    ]


def test_concurrent_creates_keep_one_category(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Параллельные запросы с одним названием создают одну категорию."""
    with ThreadPoolExecutor(2) as executor:
        attempts = [
            executor.submit(
                client.post, CATEGORIES, headers=admin_headers,
                json={"name": "Книги"},
            )
            for _ in range(2)
        ]
        statuses = sorted(
            attempt.result(timeout=10).status_code for attempt in attempts
        )
    assert statuses == [201, 409]
    assert client.get(CATEGORIES).json() == [{"id": 1, "name": "Книги"}]


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"name": None},
        {"name": " \t "},
        {"name": "К" * 101},
        {"name": "Книги\x00"},
        {"name": "Игры", "id": 2},
    ],
)
def test_invalid_category_write_preserves_data(
    client: TestClient, admin_headers: dict[str, str], payload: dict
) -> None:
    """Ошибка в названии категории не меняет данные."""
    created = client.post(
        CATEGORIES, headers=admin_headers, json={"name": "Книги"}
    )
    assert created.status_code == 201
    post = client.post(CATEGORIES, headers=admin_headers, json=payload)
    patch = client.patch(
        f"{CATEGORIES}/1", headers=admin_headers, json=payload
    )
    assert post.status_code == patch.status_code == 422
    assert client.get(CATEGORIES).json() == [created.json()]


@pytest.mark.parametrize(
    ("category_id", "status_code"),
    [(1, 404), (0, 422), (2**63, 422), ("abc", 422)],
)
def test_rename_rejects_missing_or_invalid_id(
    client: TestClient,
    admin_headers: dict[str, str],
    category_id: int | str,
    status_code: int,
) -> None:
    """Для переименования нужен ID существующей категории."""
    response = client.patch(
        f"{CATEGORIES}/{category_id}",
        headers=admin_headers,
        json={"name": "Книги"},
    )
    assert response.status_code == status_code
    assert client.get(CATEGORIES).json() == []


def test_categories_openapi(client: TestClient) -> None:
    """Проверяет описание операций с категориями в OpenAPI."""
    paths = client.get("/openapi.json").json()["paths"]
    listing = paths[CATEGORIES]["get"]
    create = paths[CATEGORIES]["post"]
    rename = paths[CATEGORIES + "/{id}"]["patch"]
    assert not listing.get("security")
    assert create["security"] == rename["security"] == [{"HTTPBearer": []}]
    assert set(listing["responses"]) == {"200", "422"}
    assert set(create["responses"]) == {"201", "401", "403", "409", "422"}
    assert set(rename["responses"]) == {
        "200", "401", "403", "404", "409", "422",
    }
