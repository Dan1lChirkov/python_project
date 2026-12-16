import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PRODUCTS = "/api/v1/products"
CATEGORIES = "/api/v1/categories"


@pytest.fixture
def product_data(client: TestClient, admin_headers: dict[str, str]) -> dict:
    """Создаёт категорию и готовит данные товара для запроса."""
    category = client.post(
        CATEGORIES, headers=admin_headers, json={"name": "Книги"}
    )
    assert category.status_code == 201
    return {
        "name": "Основы Python",
        "description": "Учебник с упражнениями",
        "category_id": category.json()["id"],
        "price": 12500,
    }


@pytest.fixture
def product(
    client: TestClient, admin_headers: dict[str, str], product_data: dict
) -> dict:
    """Добавляет товар через API администратора."""
    response = client.post(PRODUCTS, headers=admin_headers, json=product_data)
    assert response.status_code == 201
    return response.json()


def _stored_products(database_path: Path) -> list[dict]:
    """Читает сохранённые товары из базы в порядке их ID."""
    with closing(sqlite3.connect(database_path)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            "SELECT id, name, description, category_id, price, is_active "
            "FROM products ORDER BY id"
        )
        return [dict(row) for row in rows]


def test_create_active_product(
    client: TestClient,
    admin_headers: dict[str, str],
    product_data: dict,
    database_path: Path,
) -> None:
    """Новый товар сразу доступен в каталоге."""
    payload = {
        **product_data,
        "name": "  Я  ",
        "description": "  Текст ",
        "price": 0,
    }
    response = client.post(PRODUCTS, headers=admin_headers, json=payload)

    assert response.status_code == 201
    assert response.json() == {
        "id": 1,
        "name": "Я",
        "description": "Текст",
        "category_id": product_data["category_id"],
        "price": 0,
        "is_active": True,
    }
    assert response.json()["is_active"] is True
    assert _stored_products(database_path) == [response.json()]


def test_catalog_preserves_maximum_price(
    client: TestClient, admin_headers: dict[str, str], product_data: dict
) -> None:
    """Каталог хранит и фильтрует максимально допустимую цену."""
    price = 2**63 - 1
    created = client.post(
        PRODUCTS, headers=admin_headers, json={**product_data, "price": price}
    )
    assert created.status_code == 201
    assert created.json()["price"] == price

    exact = client.get(
        PRODUCTS, params={"min_price": price, "max_price": price}
    )
    assert exact.status_code == 200
    assert exact.json() == [{**created.json(), "rating": None}]
    cheaper = client.get(PRODUCTS, params={"max_price": price - 1})
    assert cheaper.status_code == 200 and cheaper.json() == []


def test_patch_changes_only_provided_fields(
    client: TestClient,
    admin_headers: dict[str, str],
    product: dict,
    database_path: Path,
) -> None:
    """Частичное обновление сохраняет остальные поля товара."""
    path = f"{PRODUCTS}/{product['id']}"
    price = client.patch(path, headers=admin_headers, json={"price": 0})
    assert price.status_code == 200
    assert price.json() == {**product, "price": 0}
    category = client.post(
        CATEGORIES, headers=admin_headers, json={"name": "Учебники"}
    )
    assert category.status_code == 201
    changes = {
        "category_id": category.json()["id"],
        "name": "К" * 255,
        "description": "Новое издание",
    }
    edited = client.patch(path, headers=admin_headers, json=changes)
    assert edited.status_code == 200
    assert edited.json() == {**price.json(), **changes}
    assert _stored_products(database_path) == [edited.json()]
    assert client.get(path).json() == {**edited.json(), "rating": None}


def test_missing_category_does_not_save_partial_changes(
    client: TestClient,
    admin_headers: dict[str, str],
    product_data: dict,
    product: dict,
    database_path: Path,
) -> None:
    """Неверная ссылка на категорию отменяет все изменения товара."""
    invalid = {**product_data, "price": 1, "category_id": 999}
    post = client.post(PRODUCTS, headers=admin_headers, json=invalid)
    patch = client.patch(
        f"{PRODUCTS}/{product['id']}", headers=admin_headers, json=invalid
    )
    assert post.status_code == patch.status_code == 404
    assert post.json() == patch.json() == {"detail": "Category not found"}
    assert _stored_products(database_path) == [product]


def test_deactivate_keeps_reviews_and_prevents_later_edits(
    client: TestClient,
    admin_headers: dict[str, str],
    product: dict,
    database_path: Path,
) -> None:
    """После снятия с продажи отзывы сохраняются, а правки запрещены."""
    path = f"{PRODUCTS}/{product['id']}"
    reviews_path = f"{path}/reviews"
    payload = {"rating": 5, "text": "Хороший учебник"}
    review = client.post(reviews_path, headers=admin_headers, json=payload)
    assert review.status_code == 201
    assert client.get(path).json() == {**product, "rating": 5.0}
    for _ in range(2):
        response = client.delete(path, headers=admin_headers)
        assert response.status_code == 204 and response.content == b""

    assert client.get(PRODUCTS).json() == []
    assert client.get(path).status_code == 404
    assert client.get(reviews_path).status_code == 404
    hidden = client.post(reviews_path, headers=admin_headers, json=payload)
    assert hidden.status_code == 404
    patch = client.patch(path, headers=admin_headers, json={"price": 1})
    assert patch.status_code == 404
    assert _stored_products(database_path) == [{**product, "is_active": False}]
    with closing(sqlite3.connect(database_path)) as connection:
        reviews = connection.execute("SELECT product_id FROM reviews")
        assert reviews.fetchall() == [(product["id"],)]


@pytest.mark.usefixtures("products")
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", PRODUCTS),
        ("PATCH", f"{PRODUCTS}/1"),
        ("DELETE", f"{PRODUCTS}/1"),
    ],
)
def test_writes_require_admin(
    client: TestClient,
    headers: dict[str, str],
    database_path: Path,
    method: str,
    path: str,
) -> None:
    """Только администратор может изменять каталог товаров."""
    before = _stored_products(database_path)
    payload = {
        "name": "Книга", "description": "Текст", "category_id": 1, "price": 1,
    }
    body = {} if method == "DELETE" else {"json": payload}
    anonymous = client.request(method, path, **body)
    assert anonymous.status_code == 401
    assert anonymous.headers["WWW-Authenticate"] == "Bearer"
    assert _stored_products(database_path) == before
    denied = client.request(method, path, headers=headers, **body)
    assert denied.status_code == 403
    assert denied.json() == {"detail": "Administrator role required"}
    assert _stored_products(database_path) == before


@pytest.mark.parametrize(
    "changes",
    [
        {"name": " \t "},
        {"name": "К" * 256},
        {"name": None},
        {"description": " "},
        {"description": "Текст\x00"},
        {"category_id": 0},
        {"category_id": True},
        {"category_id": 2**63},
        {"price": -1},
        {"price": 1.5},
        {"price": "120"},
        {"price": False},
        {"price": 2**63},
        {"price": None},
        {"is_active": False},
        {"rating": 5},
    ],
)
def test_invalid_product_write_preserves_data(
    client: TestClient,
    admin_headers: dict[str, str],
    product_data: dict,
    product: dict,
    database_path: Path,
    changes: dict,
) -> None:
    """Ошибка в данных товара не меняет каталог."""
    post = client.post(
        PRODUCTS, headers=admin_headers, json={**product_data, **changes}
    )
    patch = client.patch(
        f"{PRODUCTS}/{product['id']}", headers=admin_headers, json=changes
    )
    assert post.status_code == patch.status_code == 422
    assert _stored_products(database_path) == [product]


def test_missing_create_fields_and_empty_patch_are_rejected(
    client: TestClient, admin_headers: dict[str, str], product: dict
) -> None:
    """API отклоняет создание без обязательных полей и пустой PATCH."""
    post = client.post(PRODUCTS, headers=admin_headers, json={"name": "Книга"})
    assert post.status_code == 422
    missing = {error["loc"][-1] for error in post.json()["detail"]}
    assert missing == {"description", "category_id", "price"}
    patch = client.patch(
        f"{PRODUCTS}/{product['id']}", headers=admin_headers, json={}
    )
    assert patch.status_code == 422


@pytest.mark.parametrize(
    ("product_id", "status_code"),
    [(1, 404), (0, 422), (2**63, 422), ("abc", 422)],
)
def test_unknown_or_invalid_product_id(
    client: TestClient,
    admin_headers: dict[str, str],
    product_id: int | str,
    status_code: int,
) -> None:
    """API различает неверный ID и отсутствие товара."""
    path = f"{PRODUCTS}/{product_id}"
    patch = client.patch(path, headers=admin_headers, json={"price": 1})
    delete = client.delete(path, headers=admin_headers)
    assert patch.status_code == delete.status_code == status_code


def test_concurrent_patches_preserve_different_fields(
    client: TestClient,
    admin_headers: dict[str, str],
    product: dict,
    database_path: Path,
) -> None:
    """Параллельные правки разных полей не затирают друг друга."""
    path = f"{PRODUCTS}/{product['id']}"
    with ThreadPoolExecutor(2) as executor:
        requests = [
            executor.submit(
                client.patch, path, headers=admin_headers, json=data
            )
            for data in ({"price": 4500}, {"name": "Второе издание"})
        ]
        for request in requests:
            assert request.result(timeout=10).status_code == 200
    expected = {**product, "price": 4500, "name": "Второе издание"}
    assert _stored_products(database_path) == [expected]


def test_product_writes_openapi(client: TestClient) -> None:
    """Проверяет описание управления товарами в OpenAPI."""
    document = client.get("/openapi.json").json()
    paths = document["paths"]
    create = paths[PRODUCTS]["post"]
    update = paths[PRODUCTS + "/{id}"]["patch"]
    delete = paths[PRODUCTS + "/{id}"]["delete"]
    operations = ((create, "201"), (update, "200"), (delete, "204"))
    for operation, success in operations:
        assert operation["security"] == [{"HTTPBearer": []}]
        assert set(operation["responses"]) == {
            success, "401", "403", "404", "422",
        }
    assert "content" not in delete["responses"]["204"]
    schemas = document["components"]["schemas"]
    assert schemas["ProductUpdate"]["minProperties"] == 1
    assert schemas["ProductUpdate"]["additionalProperties"] is False
