import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

CART = "/api/v1/cart"
ITEMS = f"{CART}/items"


def _items(database_path: Path) -> list[tuple[int, int, int]]:
    """Читает из базы владельца, товар и количество для каждой позиции."""
    with closing(sqlite3.connect(database_path)) as db:
        return db.execute(
            "SELECT c.user_id, i.product_id, i.quantity "
            "FROM carts c JOIN cart_items i ON i.cart_id = c.id "
            "ORDER BY c.user_id, i.product_id"
        ).fetchall()


def _cart_count(database_path: Path) -> int:
    """Возвращает число корзин в базе."""
    with closing(sqlite3.connect(database_path)) as db:
        return db.execute("SELECT count(*) FROM carts").fetchone()[0]


def test_read_empty_cart_does_not_create_it(
    client: TestClient, headers: dict[str, str], database_path: Path
) -> None:
    """Чтение пустой корзины не создаёт запись в базе."""
    response = client.get(CART, headers=headers)
    assert response.status_code == 200
    assert response.json() == {"items": [], "total_price": 0}
    assert _cart_count(database_path) == 0


@pytest.mark.usefixtures("products")
def test_read_cart_uses_current_product_prices_and_quantities(
    client: TestClient, headers: dict[str, str], database_path: Path
) -> None:
    """Сумма корзины учитывает текущие цены и количество товаров."""
    for product_id, quantity in [(2, 3), (1, 2)]:
        added = client.put(
            f"{ITEMS}/{product_id}",
            headers=headers,
            json={"quantity": quantity},
        )
        assert added.status_code == 201

    response = client.get(CART, headers=headers)
    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "product_id": 1,
                "product_name": "Учебник",
                "category_id": 1,
                "quantity": 2,
                "unit_price": 1500,
                "subtotal": 3000,
                "is_active": True,
            },
            {
                "product_id": 2,
                "product_name": "Блокнот",
                "category_id": 2,
                "quantity": 3,
                "unit_price": 200,
                "subtotal": 600,
                "is_active": True,
            },
        ],
        "total_price": 3600,
    }

    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute("UPDATE products SET price = 0 WHERE id = 1")
    updated = client.put(f"{ITEMS}/2", headers=headers, json={"quantity": 1})
    assert updated.status_code == 200
    cart = client.get(CART, headers=headers).json()
    assert cart["total_price"] == 200
    assert [item["subtotal"] for item in cart["items"]] == [0, 200]


@pytest.mark.usefixtures("large_cart")
def test_filters_and_pagination_preserve_full_cart_total(
    client: TestClient, headers: dict[str, str]
) -> None:
    """Фильтры и пагинация не меняют общую сумму корзины."""
    for params, expected in [
        ({}, [1, 2, *range(4, 22)]),
        ({"offset": 20, "limit": 100}, [22, 23]),
        ({"category_id": 1, "limit": 2, "offset": 1}, [4, 5]),
        ({"category_id": 2}, [2]),
        ({"product_id": 1}, [1]),
        ({"category_id": 2, "product_id": 2}, [2]),
        ({"category_id": 1, "product_id": 2}, []),
        ({"product_id": 999}, []),
        ({"offset": 22}, []),
        ({"offset": 2**63 - 1}, []),
    ]:
        response = client.get(CART, headers=headers, params=params)
        assert response.status_code == 200
        cart = response.json()
        assert [row["product_id"] for row in cart["items"]] == expected
        assert cart["total_price"] == 2 * (1500 + 200 + 20 * 100)


@pytest.mark.usefixtures("products")
def test_large_cart_amounts_are_exact_integers(
    client: TestClient, headers: dict[str, str]
) -> None:
    """Большие суммы рассчитываются без потери точности."""
    quantity = 2**63 - 1
    added = client.put(
        f"{ITEMS}/1", headers=headers, json={"quantity": quantity}
    )
    assert added.status_code == 201
    response = client.get(CART, headers=headers)
    assert response.status_code == 200
    cart = response.json()
    [item] = cart["items"]
    assert item["subtotal"] == cart["total_price"] == 1500 * quantity


@pytest.mark.parametrize(
    "params",
    [
        {"category_id": 0},
        {"category_id": 2**63},
        {"product_id": 0},
        {"product_id": -1},
        {"product_id": 2**63},
        {"category_id": "invalid"},
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"offset": 2**63},
        {"user_id": 2},
        {"cart_id": 1},
    ],
)
def test_invalid_cart_filters(
    client: TestClient, headers: dict[str, str], params: dict
) -> None:
    """API отклоняет некорректные параметры корзины."""
    response = client.get(CART, headers=headers, params=params)
    assert response.status_code == 422
    [parameter] = params
    assert response.json()["detail"][0]["loc"] == ["query", parameter]


@pytest.mark.usefixtures("products")
def test_put_sets_quantity_and_delete_removes_only_that_item(
    client: TestClient,
    headers: dict[str, str],
    user: dict,
    database_path: Path,
) -> None:
    """PUT задаёт количество, а DELETE удаляет только выбранную позицию."""
    path = f"{ITEMS}/1"
    for quantity, expected in [(3, 201), (3, 200), (5, 200), (1, 200)]:
        result = client.put(path, headers=headers, json={"quantity": quantity})
        assert result.status_code == expected
        assert result.json() == {"product_id": 1, "quantity": quantity}
        assert _items(database_path) == [(user["id"], 1, quantity)]

    second = client.put(f"{ITEMS}/2", headers=headers, json={"quantity": 2})
    assert second.status_code == 201
    assert _cart_count(database_path) == 1
    deleted = client.delete(path, headers=headers)
    assert deleted.status_code == 204 and deleted.content == b""
    assert client.delete(path, headers=headers).status_code == 404
    assert _items(database_path) == [(user["id"], 2, 2)]


@pytest.mark.usefixtures("products")
def test_carts_are_scoped_to_the_owner(
    client: TestClient,
    headers: dict[str, str],
    user: dict,
    database_path: Path,
    second_buyer: tuple[int, dict[str, str]],
) -> None:
    """Покупатель видит и меняет только свою корзину."""
    other_id, other_headers = second_buyer
    path = f"{ITEMS}/1"
    first = client.put(path, headers=headers, json={"quantity": 2})
    assert first.status_code == 201
    assert client.get(CART, headers=other_headers).json() == {
        "items": [], "total_price": 0,
    }
    assert client.delete(path, headers=other_headers).status_code == 404
    assert _cart_count(database_path) == 1
    second = client.put(path, headers=other_headers, json={"quantity": 7})
    assert second.status_code == 201
    assert _items(database_path) == [
        (user["id"], 1, 2),
        (other_id, 1, 7),
    ]
    for owner, quantity in [(headers, 2), (other_headers, 7)]:
        cart = client.get(CART, headers=owner).json()
        [item] = cart["items"]
        assert item["quantity"] == quantity
        assert cart["total_price"] == quantity * 1500
    assert client.delete(path, headers=headers).status_code == 204
    assert _items(database_path) == [(other_id, 1, 7)]


@pytest.mark.usefixtures("products")
@pytest.mark.parametrize("product_id", [3, 999])
def test_unavailable_product_does_not_create_a_cart(
    client: TestClient,
    headers: dict[str, str],
    database_path: Path,
    product_id: int,
) -> None:
    """Попытка добавить недоступный товар не создаёт корзину."""
    result = client.put(
        f"{ITEMS}/{product_id}", headers=headers, json={"quantity": 1}
    )
    assert result.status_code == 404
    assert result.json() == {"detail": "Product not found"}
    assert _cart_count(database_path) == 0


@pytest.mark.usefixtures("products")
def test_inactive_item_can_still_be_removed(
    client: TestClient,
    headers: dict[str, str],
    database_path: Path,
    user: dict,
) -> None:
    """Снятый с продажи товар можно удалить из корзины."""
    path = f"{ITEMS}/1"
    added = client.put(path, headers=headers, json={"quantity": 3})
    assert added.status_code == 201
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute("UPDATE products SET is_active = 0 WHERE id = 1")
    update = client.put(path, headers=headers, json={"quantity": 4})
    assert update.status_code == 404
    assert _items(database_path) == [(user["id"], 1, 3)]
    cart = client.get(CART, headers=headers).json()
    [item] = cart["items"]
    assert item["is_active"] is False
    assert item["subtotal"] == cart["total_price"] == 4500
    assert client.delete(path, headers=headers).status_code == 204
    assert _items(database_path) == []
    assert client.get(CART, headers=headers).json() == {
        "items": [], "total_price": 0,
    }


@pytest.mark.usefixtures("products")
@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"quantity": 0},
        {"quantity": -1},
        {"quantity": 1.5},
        {"quantity": True},
        {"quantity": "3"},
        {"quantity": None},
        {"quantity": 2**63},
        {"quantity": 1, "cart_id": 1},
        {"quantity": 1, "user_id": 2},
        {"quantity": 1, "product_id": 2},
        {"quantity": 1, "price": 0},
    ],
)
def test_invalid_put_preserves_existing_item(
    client: TestClient,
    headers: dict[str, str],
    database_path: Path,
    user: dict,
    payload: dict,
) -> None:
    """Ошибка в запросе не меняет количество товара в корзине."""
    path = f"{ITEMS}/1"
    created = client.put(path, headers=headers, json={"quantity": 2})
    assert created.status_code == 201
    assert client.put(path, headers=headers, json=payload).status_code == 422
    assert _items(database_path) == [(user["id"], 1, 2)]


@pytest.mark.parametrize("product_id", [0, -1, 2**63, "invalid"])
def test_cart_rejects_invalid_product_ids(
    client: TestClient, headers: dict[str, str], product_id: str | int
) -> None:
    """API отклоняет неверный ID товара при изменении корзины."""
    path = f"{ITEMS}/{product_id}"
    put = client.put(path, headers=headers, json={"quantity": 1})
    delete = client.delete(path, headers=headers)
    assert put.status_code == delete.status_code == 422


@pytest.mark.parametrize("authorization", [None, "Bearer invalid"])
def test_cart_requires_authentication(
    client: TestClient, authorization: str | None
) -> None:
    """Все операции с корзиной требуют входа."""
    path = f"{ITEMS}/1"
    headers = {"Authorization": authorization} if authorization else {}
    get = client.get(CART, headers=headers)
    put = client.put(path, headers=headers, json={"quantity": 1})
    delete = client.delete(path, headers=headers)
    for response in (get, put, delete):
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.usefixtures("products")
@pytest.mark.parametrize("second_id", [1, 2])
def test_concurrent_first_writes_use_one_cart(
    client: TestClient,
    headers: dict[str, str],
    user: dict,
    database_path: Path,
    second_id: int,
) -> None:
    """Параллельное добавление товаров создаёт одну корзину."""
    with ThreadPoolExecutor(2) as pool:
        requests = [
            pool.submit(
                client.put,
                f"{ITEMS}/{product_id}",
                headers=headers,
                json={"quantity": 3},
            )
            for product_id in (1, second_id)
        ]
        statuses = sorted(r.result(timeout=10).status_code for r in requests)

    assert _cart_count(database_path) == 1
    if second_id == 1:
        assert statuses == [200, 201]
        assert _items(database_path) == [(user["id"], 1, 3)]
    else:
        assert statuses == [201, 201]
        assert _items(database_path) == [
            (user["id"], 1, 3),
            (user["id"], 2, 3),
        ]


def test_cart_openapi(client: TestClient) -> None:
    """Проверяет параметры, ответы и авторизацию корзины в OpenAPI."""
    document = client.get("/openapi.json").json()
    get = document["paths"][CART]["get"]
    assert get["security"] == [{"HTTPBearer": []}]
    assert set(get["responses"]) == {"200", "401", "422"}
    assert {param["name"] for param in get["parameters"]} == {
        "category_id", "product_id", "limit", "offset",
    }
    operations = document["paths"][ITEMS + "/{product_id}"]
    put = operations["put"]
    delete = operations["delete"]
    assert put["security"] == delete["security"] == [{"HTTPBearer": []}]
    assert set(put["responses"]) == {"200", "201", "401", "404", "422"}
    assert set(delete["responses"]) == {"204", "401", "404", "422"}
    assert "content" not in delete["responses"]["204"]
    schemas = document["components"]["schemas"]
    assert set(schemas["CartResponse"]["required"]) == {"items", "total_price"}
    assert schemas["CartItemRequest"]["required"] == ["quantity"]
    assert set(schemas["CartItemResponse"]["properties"]) == {
        "product_id", "quantity",
    }
