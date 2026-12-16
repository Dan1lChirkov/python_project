import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

PRODUCTS = "/api/v1/products"
VIEWS = f"{PRODUCTS}/1/views"
HISTORY = "/api/v1/me/view-history"


def _views(database_path: Path) -> list[tuple[int, int, datetime]]:
    """Читает из базы просмотры с указанием владельца, товара и времени."""
    with closing(sqlite3.connect(database_path)) as db:
        rows = db.execute(
            "SELECT user_id, product_id, viewed_at FROM product_views "
            "ORDER BY user_id, product_id"
        )
        return [
            (
                user_id,
                product_id,
                datetime.fromisoformat(time).replace(tzinfo=UTC),
            )
            for user_id, product_id, time in rows
        ]


@pytest.mark.usefixtures("products")
def test_record_view_keeps_latest_timestamp(
    client: TestClient,
    headers: dict[str, str],
    user: dict,
    database_path: Path,
) -> None:
    """Запоздалый запрос не меняет время последнего просмотра."""
    card = client.get(f"{PRODUCTS}/1", headers=headers)
    assert card.status_code == 200
    assert _views(database_path) == []

    first = datetime(2026, 12, 13, 10, tzinfo=UTC)
    later = first + timedelta(microseconds=1)
    with patch("app.services.product_views.datetime") as clock:
        cases = [(first, first), (later, later), (first, later)]
        for timestamp, expected in cases:
            clock.now.return_value = timestamp
            response = client.post(VIEWS, headers=headers)
            assert response.status_code == 200
            data = response.json()
            assert set(data) == {"product_id", "viewed_at"}
            assert data["product_id"] == 1
            assert datetime.fromisoformat(data["viewed_at"]) == expected
            assert _views(database_path) == [(user["id"], 1, expected)]


@pytest.mark.usefixtures("products")
def test_views_are_scoped_to_user_and_product(
    client: TestClient,
    headers: dict[str, str],
    user: dict,
    database_path: Path,
    second_buyer: tuple[int, dict[str, str]],
) -> None:
    """Просмотры разных пользователей и товаров хранятся отдельно."""
    other_id, other_headers = second_buyer

    assert client.post(VIEWS, headers=headers).status_code == 200
    second_product = client.post(f"{PRODUCTS}/2/views", headers=headers)
    assert second_product.status_code == 200
    empty = client.get(HISTORY, headers=other_headers)
    assert empty.status_code == 200 and empty.json() == []
    other_view = client.post(VIEWS, headers=other_headers)
    assert other_view.status_code == 200
    before = _views(database_path)
    assert [(owner, product) for owner, product, _ in before] == [
        (user["id"], 1),
        (user["id"], 2),
        (other_id, 1),
    ]
    assert client.post(VIEWS, headers=headers).status_code == 200
    assert _views(database_path)[1:] == before[1:]
    first_history = client.get(HISTORY, headers=headers).json()
    assert {item["product_id"] for item in first_history} == {1, 2}
    [other_item] = client.get(HISTORY, headers=other_headers).json()
    assert other_item["product_id"] == 1
    assert other_item["viewed_at"] == other_view.json()["viewed_at"]


@pytest.mark.usefixtures("products")
def test_concurrent_views_create_one_record(
    client: TestClient,
    headers: dict[str, str],
    user: dict,
    database_path: Path,
) -> None:
    """Одновременные просмотры создают одну запись в истории."""
    barrier = Barrier(2, timeout=5)

    def record_view() -> datetime:
        """Отправляет запрос одновременно с другим потоком и читает время."""
        barrier.wait()
        response = client.post(VIEWS, headers=headers)
        assert response.status_code == 200
        return datetime.fromisoformat(response.json()["viewed_at"])

    with ThreadPoolExecutor(2) as pool:
        requests = [pool.submit(record_view) for _ in range(2)]
        latest = max(request.result(timeout=10) for request in requests)
    assert _views(database_path) == [(user["id"], 1, latest)]


@pytest.mark.usefixtures("products")
def test_deactivation_preserves_existing_view(
    client: TestClient, headers: dict[str, str], database_path: Path
) -> None:
    """Снятый с продажи товар остаётся в истории просмотров."""
    assert client.post(VIEWS, headers=headers).status_code == 200
    previous = _views(database_path)
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute(
            "UPDATE products SET name = ?, price = 999, is_active = 0 "
            "WHERE id = 1",
            ("Новое название",),
        )
    response = client.post(VIEWS, headers=headers)
    assert response.status_code == 404
    assert _views(database_path) == previous
    [item] = client.get(HISTORY, headers=headers).json()
    assert item["is_active"] is False
    assert item["product_name"] == "Новое название"
    assert item["price"] == 999
    assert datetime.fromisoformat(item["viewed_at"]) == previous[0][2]


@pytest.mark.usefixtures("products")
@pytest.mark.parametrize(
    ("product_id", "status_code"),
    [(3, 404), (999, 404), (0, 422), (-1, 422), (2**63, 422), ("abc", 422)],
)
def test_invalid_or_unavailable_product_does_not_create_view(
    client: TestClient,
    headers: dict[str, str],
    database_path: Path,
    product_id: int | str,
    status_code: int,
) -> None:
    """Ошибочный запрос не добавляет запись в историю."""
    response = client.post(f"{PRODUCTS}/{product_id}/views", headers=headers)
    assert response.status_code == status_code
    assert _views(database_path) == []


@pytest.mark.usefixtures("products")
@pytest.mark.parametrize("authorization", [None, "Bearer invalid"])
def test_view_requires_authentication(
    client: TestClient, database_path: Path, authorization: str | None
) -> None:
    """История и запись просмотров доступны только после входа."""
    headers = {"Authorization": authorization} if authorization else {}
    for response in (
        client.post(VIEWS, headers=headers),
        client.get(HISTORY, headers=headers),
    ):
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"
    assert _views(database_path) == []


@pytest.mark.usefixtures("products")
def test_repeat_view_moves_product_to_top_without_duplicates(
    client: TestClient, headers: dict[str, str], database_path: Path
) -> None:
    """Повторный просмотр поднимает товар в начало истории без дублей."""
    start = datetime(2026, 12, 13, 10, tzinfo=UTC)
    with patch("app.services.product_views.datetime") as clock:
        for seconds, product_id in enumerate((1, 2, 1)):
            clock.now.return_value = start + timedelta(seconds=seconds)
            response = client.post(
                f"{PRODUCTS}/{product_id}/views", headers=headers
            )
            assert response.status_code == 200
            if seconds == 1:
                page = client.get(HISTORY, headers=headers).json()
                assert [item["product_id"] for item in page] == [2, 1]

    before = _views(database_path)
    result = client.get(HISTORY, headers=headers)
    assert result.status_code == 200
    assert result.json() == [
        {
            "product_id": 1,
            "viewed_at": "2026-12-13T10:00:02Z",
            "product_name": "Учебник",
            "category_id": 1,
            "price": 1500,
            "is_active": True,
        },
        {
            "product_id": 2,
            "viewed_at": "2026-12-13T10:00:01Z",
            "product_name": "Блокнот",
            "category_id": 2,
            "price": 200,
            "is_active": True,
        },
    ]
    assert _views(database_path) == before


def test_history_pagination_is_stable_for_equal_timestamps(
    client: TestClient,
    headers: dict[str, str],
    user: dict,
    database_path: Path,
) -> None:
    """При одинаковом времени просмотра порядок задаёт ID товара."""
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("INSERT INTO categories (id, name) VALUES (1, 'Книги')")
        db.executemany(
            "INSERT INTO products (id, name, category_id, description, price) "
            "VALUES (?, 'Книга', 1, 'Описание', 100)",
            [(i,) for i in range(1, 23)],
        )
        db.execute(
            "INSERT INTO product_views (user_id, product_id, viewed_at) "
            "SELECT ?, id, '2026-12-13 12:00:00' FROM products",
            (user["id"],),
        )

    first = client.get(HISTORY, headers=headers)
    assert first.status_code == 200
    first_ids = [row["product_id"] for row in first.json()]
    assert first_ids == list(range(22, 2, -1))
    last = client.get(
        HISTORY, headers=headers, params={"limit": 100, "offset": 20}
    )
    assert [row["product_id"] for row in last.json()] == [2, 1]
    beyond = client.get(HISTORY, headers=headers, params={"offset": 22})
    assert beyond.status_code == 200 and beyond.json() == []


@pytest.mark.parametrize(
    "params", [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"offset": 2**63}]
)
def test_invalid_history_pagination(
    client: TestClient, headers: dict[str, str], params: dict[str, int]
) -> None:
    """API отклоняет неверные параметры страницы истории просмотров."""
    response = client.get(HISTORY, headers=headers, params=params)
    assert response.status_code == 422
    [parameter] = params
    assert response.json()["detail"][0]["loc"] == ["query", parameter]


def test_view_history_openapi(client: TestClient) -> None:
    """Проверяет описание истории просмотров в OpenAPI."""
    document = client.get("/openapi.json").json()
    operation = document["paths"][HISTORY]["get"]
    assert operation["security"] == [{"HTTPBearer": []}]
    assert set(operation["responses"]) == {"200", "401", "422"}
    assert {parameter["name"] for parameter in operation["parameters"]} == {
        "limit", "offset",
    }


def test_record_product_view_openapi(client: TestClient) -> None:
    """Проверяет описание записи просмотра в OpenAPI."""
    document = client.get("/openapi.json").json()
    operation = document["paths"][PRODUCTS + "/{id}/views"]["post"]
    assert operation["security"] == [{"HTTPBearer": []}]
    assert "requestBody" not in operation
    assert set(operation["responses"]) == {"200", "401", "404", "422"}
    schema = document["components"]["schemas"]["ProductViewResponse"]
    assert set(schema["required"]) == {"product_id", "viewed_at"}
    assert schema["properties"]["viewed_at"]["format"] == "date-time"
