import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PRODUCTS = "/api/v1/products"


@pytest.fixture
def reviews_path(database_path: Path) -> str:
    """Создаёт товары и возвращает путь к отзывам первого товара."""
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("INSERT INTO categories (id, name) VALUES (1, 'Книги')")
        db.executemany(
            "INSERT INTO products (id, name, category_id, description, price) "
            "VALUES (?, ?, 1, 'Описание', 100)",
            [(1, "Учебник"), (2, "Справочник")],
        )
    return f"{PRODUCTS}/1/reviews"


def test_review_uses_current_user_and_updates_rating(
    client: TestClient,
    reviews_path: str,
    headers: dict[str, str],
    user: dict,
    second_buyer: tuple[int, dict[str, str]],
) -> None:
    """Отзыв сохраняется от имени покупателя и меняет рейтинг."""
    empty = client.get(reviews_path)
    assert empty.status_code == 200 and empty.json() == []
    assert client.get(f"{PRODUCTS}/1").json()["rating"] is None

    response = client.post(
        reviews_path, headers=headers, json={"rating": 1, "text": "  Отзыв  "}
    )
    assert response.status_code == 201
    review = response.json()
    assert datetime.fromisoformat(review["created_at"]).tzinfo == UTC
    assert review == {
        "id": 1,
        "product_id": 1,
        "user_id": user["id"],
        "rating": 1,
        "text": "Отзыв",
        "created_at": review["created_at"],
    }
    assert client.get(reviews_path).json() == [review]
    assert client.get(f"{PRODUCTS}/1").json()["rating"] == 1
    assert client.get(f"{PRODUCTS}/2/reviews").json() == []

    other_id, other_headers = second_buyer
    second = client.post(
        reviews_path,
        headers=other_headers,
        json={"rating": 4, "text": "Полезно"},
    )
    assert second.status_code == 201
    assert second.json()["user_id"] == other_id
    assert client.get(reviews_path).json() == [second.json(), review]
    detail = client.get(f"{PRODUCTS}/1").json()
    assert detail["rating"] == 2.5
    assert client.get(PRODUCTS, params={"min_rating": 2.5}).json() == [detail]
    assert client.get(PRODUCTS, params={"min_rating": 3}).json() == []


def test_only_one_review_per_user_and_product(
    client: TestClient, reviews_path: str, headers: dict[str, str]
) -> None:
    """Покупатель может оставить только один отзыв на каждый товар."""
    first = client.post(
        reviews_path, headers=headers, json={"rating": 5, "text": "Отлично"}
    )
    assert first.status_code == 201
    payload = {"rating": 2, "text": "Другой текст"}
    duplicate = client.post(reviews_path, headers=headers, json=payload)
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": "Product already reviewed"}
    assert client.get(reviews_path).json() == [first.json()]
    assert client.get(f"{PRODUCTS}/1").json()["rating"] == 5

    another = client.post(
        f"{PRODUCTS}/2/reviews", headers=headers, json=payload
    )
    assert another.status_code == 201
    assert another.json()["product_id"] == 2
    assert client.get(f"{PRODUCTS}/2/reviews").json() == [another.json()]


def test_parallel_reviews_save_only_one_record(
    client: TestClient, reviews_path: str, headers: dict[str, str]
) -> None:
    """При одновременной отправке двух отзывов сохраняется один."""
    with ThreadPoolExecutor(2) as pool:
        attempts = [
            pool.submit(
                client.post,
                reviews_path,
                headers=headers,
                json={"rating": rating, "text": "Оценка"},
            )
            for rating in (1, 5)
        ]
        responses = [attempt.result(timeout=10) for attempt in attempts]

    assert sorted(response.status_code for response in responses) == [201, 409]
    [saved] = [r.json() for r in responses if r.status_code == 201]
    assert client.get(reviews_path).json() == [saved]
    assert client.get(f"{PRODUCTS}/1").json()["rating"] == saved["rating"]


def test_reviews_use_stable_pagination(
    client: TestClient, reviews_path: str, database_path: Path
) -> None:
    """При одинаковом времени публикации порядок отзывов задаёт ID."""
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executemany(
            "INSERT INTO users "
            "(id, login, first_name, last_name, password_hash) "
            "VALUES (?, ?, 'Имя', 'Фамилия', 'fixture')",
            [(i, f"reader{i}") for i in range(1, 23)],
        )
        db.executemany(
            "INSERT INTO reviews "
            "(id, user_id, product_id, rating, text, created_at) "
            "VALUES (?, ?, 1, 4, 'Отзыв', '2026-01-01 10:00:00')",
            [(i, i) for i in range(1, 23)],
        )
        db.execute(
            "UPDATE reviews SET created_at = ? WHERE id = 1",
            ("2026-01-02 10:00:00",),
        )
    page = client.get(reviews_path)
    assert page.status_code == 200
    assert [row["id"] for row in page.json()] == [1, *range(22, 3, -1)]
    last = client.get(reviews_path, params={"limit": 2, "offset": 20})
    assert [row["id"] for row in last.json()] == [3, 2]
    beyond = client.get(reviews_path, params={"offset": 22})
    assert beyond.status_code == 200 and beyond.json() == []


@pytest.mark.parametrize(
    "params", [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"offset": 2**63}]
)
def test_invalid_pagination(
    client: TestClient, reviews_path: str, params: dict
) -> None:
    """API отклоняет неверные параметры страницы отзывов."""
    response = client.get(reviews_path, params=params)
    assert response.status_code == 422
    [parameter] = params
    assert response.json()["detail"][0]["loc"] == ["query", parameter]


@pytest.mark.parametrize("authorization", [None, "Bearer invalid"])
def test_post_requires_authentication(
    client: TestClient, reviews_path: str, authorization: str | None
) -> None:
    """Для публикации отзыва нужно войти в аккаунт."""
    headers = {"Authorization": authorization} if authorization else {}
    response = client.post(
        reviews_path, headers=headers, json={"text": "Отзыв", "rating": 5}
    )
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert client.get(reviews_path).json() == []


@pytest.mark.parametrize(
    "payload",
    [
        {"text": "Отзыв"},
        {"rating": 5},
        {"rating": 0, "text": "Отзыв"},
        {"rating": 6, "text": "Отзыв"},
        {"rating": 3.5, "text": "Отзыв"},
        {"rating": True, "text": "Отзыв"},
        {"rating": "5", "text": "Отзыв"},
        {"rating": 5, "text": "  \t\n "},
        {"rating": 5, "text": "Отзыв\x00"},
        {"rating": 5, "text": "Отзыв", "user_id": 100},
        {"rating": 5, "text": "Отзыв", "product_id": 2},
    ],
)
def test_invalid_review_is_not_saved(
    client: TestClient,
    reviews_path: str,
    headers: dict[str, str],
    payload: dict,
) -> None:
    """Некорректный отзыв не сохраняется и не влияет на рейтинг."""
    response = client.post(reviews_path, headers=headers, json=payload)
    assert response.status_code == 422
    assert client.get(reviews_path).json() == []
    assert client.get(f"{PRODUCTS}/1").json()["rating"] is None


@pytest.mark.parametrize(
    ("product_id", "expected"),
    [(999, 404), (0, 422), (2**63, 422), ("abc", 422)],
)
def test_missing_or_invalid_product(
    client: TestClient,
    headers: dict[str, str],
    product_id: int | str,
    expected: int,
) -> None:
    """API проверяет ID и наличие товара при чтении и записи отзывов."""
    path = f"{PRODUCTS}/{product_id}/reviews"
    listing = client.get(path)
    post = client.post(path, headers=headers, json={"rating": 5, "text": "Да"})
    assert listing.status_code == post.status_code == expected


def test_reviews_openapi(client: TestClient) -> None:
    """Проверяет описание операций с отзывами в OpenAPI."""
    paths = client.get("/openapi.json").json()["paths"]
    operations = paths[PRODUCTS + "/{id}/reviews"]
    assert not operations["get"].get("security")
    assert operations["post"]["security"] == [{"HTTPBearer": []}]
    assert set(operations["get"]["responses"]) == {"200", "404", "422"}
    assert set(operations["post"]["responses"]) == {
        "201", "401", "404", "409", "422",
    }
