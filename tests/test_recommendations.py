import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

RECOMMENDATIONS = "/api/v1/me/recommendations"
HISTORY = "/api/v1/me/view-history"
PRODUCTS = "/api/v1/products"


@pytest.fixture
def recommendation_catalog(database_path: Path, products: None) -> None:
    """Готовит товары разных категорий с оценками и без них."""
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("INSERT INTO categories (id, name) VALUES (3, 'Игры')")
        db.executemany(
            "INSERT INTO products "
            "(id, name, category_id, description, price) "
            "VALUES (?, ?, ?, 'Описание', 100)",
            [
                (4, "Учебник по математике", 1),
                (5, "Роман", 1),
                (6, "Ручка", 2),
                (7, "Шахматы", 3),
                (8, "Шашки", 3),
            ],
        )
        db.executemany(
            "INSERT INTO users "
            "(id, login, first_name, last_name, password_hash) "
            "VALUES (?, ?, 'Имя', 'Фамилия', 'fixture')",
            [(101, "reader"), (102, "author")],
        )
        db.executemany(
            "INSERT INTO reviews (product_id, user_id, rating, text) "
            "VALUES (?, ?, ?, 'Отзыв')",
            [
                (3, 101, 5),
                (4, 101, 5),
                (4, 102, 2),
                (5, 101, 4),
                (6, 101, 5),
                (7, 101, 4),
            ],
        )


def _view(
    client: TestClient, headers: dict[str, str], product_id: int
) -> None:
    """Записывает просмотр товара через API."""
    response = client.post(f"{PRODUCTS}/{product_id}/views", headers=headers)
    assert response.status_code == 200


def _recommended_ids(
    client: TestClient, headers: dict[str, str], **params: int
) -> list[int]:
    """Возвращает ID товаров в порядке рекомендаций."""
    result = client.get(RECOMMENDATIONS, headers=headers, params=params)
    assert result.status_code == 200
    return [item["id"] for item in result.json()]


@pytest.mark.usefixtures("recommendation_catalog")
def test_empty_history_uses_catalog_ratings_and_stable_ties(
    client: TestClient, headers: dict[str, str]
) -> None:
    """При пустой истории порядок определяют рейтинг и ID."""
    catalog = {row["id"]: row for row in client.get(PRODUCTS).json()}
    response = client.get(RECOMMENDATIONS, headers=headers)
    assert response.status_code == 200
    assert response.json() == [catalog[i] for i in (6, 5, 7, 4, 1, 2, 8)]
    assert client.get(HISTORY, headers=headers).json() == []


@pytest.mark.usefixtures("recommendation_catalog")
def test_category_interest_counts_distinct_products(
    client: TestClient, headers: dict[str, str]
) -> None:
    """Повторные просмотры товара не повышают приоритет категории."""
    _view(client, headers, 1)
    assert _recommended_ids(client, headers) == [5, 4, 6, 7, 2, 8]

    _view(client, headers, 2)
    assert _recommended_ids(client, headers) == [6, 5, 4, 7, 8]

    _view(client, headers, 4)
    _view(client, headers, 2)
    assert _recommended_ids(client, headers) == [5, 6, 7, 8]
    assert _recommended_ids(client, headers, limit=2) == [5, 6]
    assert _recommended_ids(client, headers, limit=2, offset=2) == [7, 8]
    assert _recommended_ids(client, headers, offset=4) == []


@pytest.mark.usefixtures("recommendation_catalog")
def test_old_views_are_excluded_but_only_recent_views_affect_priority(
    client: TestClient,
    headers: dict[str, str],
    user: dict,
    database_path: Path,
) -> None:
    """Старые просмотры исключают товар, но не влияют на приоритет."""
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executemany(
            "INSERT INTO products "
            "(id, name, category_id, description, price) "
            "VALUES (?, 'Блокнот', 2, 'Описание', 100)",
            [(i,) for i in range(11, 31)],
        )
        # Время совпадает, поэтому порядок зависит от ID товара.
        db.executemany(
            "INSERT INTO product_views (user_id, product_id, viewed_at) "
            "VALUES (?, ?, '2026-01-01 10:00:00')",
            [(user["id"], i) for i in (1, *range(11, 31))],
        )

    assert _recommended_ids(client, headers) == [6, 2, 5, 7, 4, 8]
    with patch("app.services.product_views.datetime") as clock:
        clock.now.return_value = datetime(2026, 1, 2, tzinfo=UTC)
        _view(client, headers, 1)
    assert _recommended_ids(client, headers) == [6, 2, 5, 4, 7, 8]


@pytest.mark.usefixtures("recommendation_catalog")
def test_recommendations_use_only_the_current_users_history(
    client: TestClient,
    headers: dict[str, str],
    second_buyer: tuple[int, dict[str, str]],
) -> None:
    """Чужая история просмотров не влияет на рекомендации."""
    _, other_headers = second_buyer

    _view(client, headers, 1)
    _view(client, other_headers, 2)
    assert _recommended_ids(client, headers) == [5, 4, 6, 7, 2, 8]
    assert _recommended_ids(client, other_headers) == [6, 5, 7, 4, 1, 8]


@pytest.mark.usefixtures("recommendation_catalog")
def test_new_review_changes_recommendation_order(
    client: TestClient, headers: dict[str, str]
) -> None:
    """Новая оценка меняет порядок рекомендаций."""
    _view(client, headers, 1)
    assert _recommended_ids(client, headers, limit=2) == [5, 4]
    review = client.post(
        f"{PRODUCTS}/4/reviews",
        headers=headers,
        json={"rating": 5, "text": "Полезная книга"},
    )
    assert review.status_code == 201
    assert _recommended_ids(client, headers, limit=2) == [4, 5]


@pytest.mark.usefixtures("products")
def test_no_unseen_active_products_returns_empty_list(
    client: TestClient, headers: dict[str, str]
) -> None:
    """Когда все доступные товары просмотрены, список пуст."""
    _view(client, headers, 1)
    _view(client, headers, 2)
    assert _recommended_ids(client, headers) == []


@pytest.mark.parametrize("authorization", [None, "Bearer invalid"])
def test_recommendations_require_authentication(
    client: TestClient, authorization: str | None
) -> None:
    """Для получения рекомендаций нужно войти в аккаунт."""
    headers = {"Authorization": authorization} if authorization else {}
    response = client.get(RECOMMENDATIONS, headers=headers)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "params", [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"offset": 2**63}]
)
def test_invalid_recommendation_pagination(
    client: TestClient, headers: dict[str, str], params: dict[str, int]
) -> None:
    """API отклоняет неверные параметры страницы рекомендаций."""
    response = client.get(RECOMMENDATIONS, headers=headers, params=params)
    assert response.status_code == 422
    [parameter] = params
    assert response.json()["detail"][0]["loc"] == ["query", parameter]


def test_recommendations_openapi(client: TestClient) -> None:
    """Проверяет описание рекомендаций в OpenAPI."""
    paths = client.get("/openapi.json").json()["paths"]
    operation = paths[RECOMMENDATIONS]["get"]
    assert operation["security"] == [{"HTTPBearer": []}]
    assert set(operation["responses"]) == {"200", "401", "422"}
    assert {param["name"] for param in operation["parameters"]} == {
        "limit", "offset",
    }
    response = operation["responses"]["200"]["content"]["application/json"]
    assert response["schema"]["type"] == "array"
    assert response["schema"]["items"]["$ref"] == (
        "#/components/schemas/CatalogProduct"
    )
