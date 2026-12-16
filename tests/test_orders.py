import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

ORDERS = "/api/v1/orders"
CART = "/api/v1/cart"
DELIVERY = {
    "recipient_name": "Иван Иванов",
    "phone": "+7 (900) 000-00-00",
    "delivery_address": "Москва, Тестовая улица, 1",
}


@pytest.fixture
def filled_cart(
    client: TestClient, headers: dict[str, str], products: None
) -> dict:
    """Добавляет в корзину два товара и возвращает её содержимое."""
    for product_id, quantity in [(2, 3), (1, 2)]:
        added = client.put(
            f"{CART}/items/{product_id}",
            headers=headers,
            json={"quantity": quantity},
        )
        assert added.status_code == 201
    response = client.get(CART, headers=headers)
    assert response.status_code == 200
    return response.json()


def _order_counts(database_path: Path) -> tuple[int, int]:
    """Считает заказы и их позиции в базе."""
    with closing(sqlite3.connect(database_path)) as db:
        return db.execute(
            "SELECT (SELECT count(*) FROM orders), "
            "(SELECT count(*) FROM order_items)"
        ).fetchone()


@pytest.mark.usefixtures("filled_cart")
def test_checkout_saves_current_prices_and_clears_the_cart(
    client: TestClient,
    headers: dict[str, str],
    user: dict,
    database_path: Path,
) -> None:
    """Заказ фиксирует цены на момент покупки и очищает корзину."""
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute(
            "UPDATE products SET name = ?, price = ? WHERE id = 1",
            ("Новое издание", 1700),
        )
    payload = {**DELIVERY, "recipient_name": "  Иван Иванов  "}
    response = client.post(ORDERS, headers=headers, json=payload)

    assert response.status_code == 201
    order = response.json()
    assert datetime.fromisoformat(order["created_at"]).tzinfo == UTC
    assert order == {
        "id": 1,
        **DELIVERY,
        "created_at": order["created_at"],
        "items": [
            {
                "product_id": 1,
                "product_name": "Новое издание",
                "quantity": 2,
                "unit_price": 1700,
                "subtotal": 3400,
            },
            {
                "product_id": 2,
                "product_name": "Блокнот",
                "quantity": 3,
                "unit_price": 200,
                "subtotal": 600,
            },
        ],
        "total_price": 4000,
    }
    assert client.get(CART, headers=headers).json() == {
        "items": [], "total_price": 0,
    }
    with closing(sqlite3.connect(database_path)) as db, db:
        saved = db.execute(
            "SELECT user_id, recipient_name, phone, delivery_address "
            "FROM orders WHERE id = ?", (order["id"],)
        ).fetchone()
        assert saved == (user["id"], *DELIVERY.values())
        db.execute(
            "UPDATE products SET price = 0, name = ?, is_active = 0",
            ("Другая книга",),
        )
        items = db.execute(
            "SELECT product_id, product_name, quantity, unit_price "
            "FROM order_items WHERE order_id = ? ORDER BY product_id",
            (order["id"],),
        ).fetchall()
    assert items == [(1, "Новое издание", 2, 1700), (2, "Блокнот", 3, 200)]
    detail = client.get(f"{ORDERS}/{order['id']}", headers=headers)
    assert detail.status_code == 200 and detail.json() == order
    history = client.get(ORDERS, headers=headers)
    assert history.status_code == 200
    assert history.json() == [
        {
            "id": order["id"],
            "created_at": order["created_at"],
            "total_price": 4000,
        }
    ]


@pytest.mark.usefixtures("products")
def test_checkout_uses_entire_cart_and_exact_integer_amounts(
    client: TestClient,
    headers: dict[str, str],
    user: dict,
    database_path: Path,
) -> None:
    """В сумму заказа входят все страницы корзины без потери точности."""
    quantity = 2**63 - 1
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executemany(
            "INSERT INTO products "
            "(id, name, category_id, description, price) "
            "VALUES (?, 'Книга', 1, 'Описание', 100)",
            [(i,) for i in range(4, 25)],
        )
        db.execute("INSERT INTO carts (user_id) VALUES (?)", (user["id"],))
        db.execute(
            "INSERT INTO cart_items (cart_id, product_id, quantity) "
            "SELECT c.id, p.id, 1 FROM carts c CROSS JOIN products p "
            "WHERE c.user_id = ? AND p.is_active = 1",
            (user["id"],),
        )
        db.execute(
            "UPDATE cart_items SET quantity = ? WHERE product_id = 1",
            (quantity,),
        )
        db.execute("UPDATE products SET price = 0 WHERE id = 2")
    page = client.get(CART, headers=headers, params={"limit": 1})
    assert len(page.json()["items"]) == 1
    response = client.post(ORDERS, headers=headers, json=DELIVERY)
    assert response.status_code == 201
    order = response.json()
    assert len(order["items"]) == 23
    assert order["total_price"] == 1500 * quantity + 2100
    assert order["total_price"] == page.json()["total_price"]
    assert _order_counts(database_path) == (1, 23)
    detail = client.get(f"{ORDERS}/{order['id']}", headers=headers)
    assert detail.json() == order
    [summary] = client.get(ORDERS, headers=headers).json()
    assert summary["total_price"] == order["total_price"]


def test_checkout_requires_a_nonempty_cart(
    client: TestClient, headers: dict[str, str], database_path: Path
) -> None:
    """Из пустой корзины нельзя оформить заказ."""
    response = client.post(ORDERS, headers=headers, json=DELIVERY)
    assert response.status_code == 409
    assert response.json() == {"detail": "Cart is empty"}
    assert _order_counts(database_path) == (0, 0)


@pytest.mark.usefixtures("filled_cart")
def test_unavailable_product_prevents_partial_order(
    client: TestClient, headers: dict[str, str], database_path: Path
) -> None:
    """Недоступный товар отменяет оформление всего заказа."""
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute("UPDATE products SET is_active = 0 WHERE id = 2")
    before = client.get(CART, headers=headers).json()
    rejected = client.post(ORDERS, headers=headers, json=DELIVERY)
    assert rejected.status_code == 409
    assert rejected.json() == {"detail": "Cart contains unavailable products"}
    assert _order_counts(database_path) == (0, 0)
    assert client.get(CART, headers=headers).json() == before

    removed = client.delete(f"{CART}/items/2", headers=headers)
    assert removed.status_code == 204
    retry = client.post(ORDERS, headers=headers, json=DELIVERY)
    assert retry.status_code == 201
    assert retry.json()["total_price"] == 3000
    assert _order_counts(database_path) == (1, 1)


@pytest.mark.parametrize(
    "event", ["AFTER INSERT ON order_items", "AFTER DELETE ON cart_items"]
)
def test_checkout_rolls_back_on_partial_write(
    client: TestClient,
    headers: dict[str, str],
    database_path: Path,
    filled_cart: dict,
    event: str,
) -> None:
    """При сбое записи заказ откатывается, а корзина сохраняется."""
    with closing(sqlite3.connect(database_path)) as db, db:
        # RAISE(FAIL) оставляет сделанные записи до отката транзакции.
        db.execute(
            f"CREATE TRIGGER fail_checkout {event} "
            "BEGIN SELECT RAISE(FAIL, 'test checkout failure'); END"
        )
    with pytest.raises(IntegrityError, match="test checkout failure"):
        client.post(ORDERS, headers=headers, json=DELIVERY)
    assert _order_counts(database_path) == (0, 0)
    assert client.get(CART, headers=headers).json() == filled_cart

    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute("DROP TRIGGER fail_checkout")
    retry = client.post(ORDERS, headers=headers, json=DELIVERY)
    assert retry.status_code == 201
    assert retry.json()["total_price"] == filled_cart["total_price"]
    assert _order_counts(database_path) == (1, 2)
    assert client.get(CART, headers=headers).json() == {
        "items": [], "total_price": 0,
    }


@pytest.mark.usefixtures("filled_cart")
def test_checkout_and_order_history_are_scoped_to_the_owner(
    client: TestClient,
    headers: dict[str, str],
    database_path: Path,
    second_buyer: tuple[int, dict[str, str]],
) -> None:
    """Покупатель оформляет и просматривает только свои заказы."""
    _, other_headers = second_buyer
    added = client.put(
        f"{CART}/items/1", headers=other_headers, json={"quantity": 7}
    )
    assert added.status_code == 201
    response = client.post(ORDERS, headers=headers, json=DELIVERY)
    assert response.status_code == 201
    assert response.json()["total_price"] == 3600
    untouched = client.get(CART, headers=other_headers).json()
    assert untouched["total_price"] == 7 * 1500
    assert _order_counts(database_path) == (1, 2)

    first_id = response.json()["id"]
    empty = client.get(ORDERS, headers=other_headers)
    assert empty.status_code == 200 and empty.json() == []
    foreign = client.get(f"{ORDERS}/{first_id}", headers=other_headers)
    unknown = client.get(f"{ORDERS}/999", headers=other_headers)
    assert foreign.status_code == unknown.status_code == 404
    assert foreign.json() == unknown.json() == {"detail": "Order not found"}

    second = client.post(ORDERS, headers=other_headers, json=DELIVERY)
    assert second.status_code == 201
    second_id = second.json()["id"]
    denied = client.get(f"{ORDERS}/{second_id}", headers=headers)
    assert denied.status_code == 404
    owners = [(headers, first_id), (other_headers, second_id)]
    for owner, expected_id in owners:
        history = client.get(ORDERS, headers=owner)
        assert history.status_code == 200
        assert [row["id"] for row in history.json()] == [expected_id]


@pytest.mark.usefixtures("filled_cart")
def test_parallel_and_repeated_checkout_create_one_order(
    client: TestClient, headers: dict[str, str], database_path: Path
) -> None:
    """Повторные и одновременные запросы создают один заказ."""
    barrier = Barrier(2, timeout=5)

    def checkout() -> int:
        """Ждёт второй поток и отправляет запрос на оформление."""
        barrier.wait()
        return client.post(ORDERS, headers=headers, json=DELIVERY).status_code

    with ThreadPoolExecutor(2) as pool:
        requests = [pool.submit(checkout) for _ in range(2)]
        statuses = sorted(request.result(timeout=10) for request in requests)

    assert statuses == [201, 409]
    repeated = client.post(ORDERS, headers=headers, json=DELIVERY)
    assert repeated.status_code == 409
    assert _order_counts(database_path) == (1, 2)
    assert client.get(CART, headers=headers).json()["items"] == []


@pytest.mark.usefixtures("products")
def test_new_cart_contents_can_be_ordered_again(
    client: TestClient, headers: dict[str, str], database_path: Path
) -> None:
    """После пополнения корзины можно оформить следующий заказ."""
    order_ids = set()
    for phone in ("1234567", "+123456789012345"):
        added = client.put(
            f"{CART}/items/1", headers=headers, json={"quantity": 1}
        )
        assert added.status_code == 201
        response = client.post(
            ORDERS, headers=headers, json={**DELIVERY, "phone": phone}
        )
        assert response.status_code == 201
        assert response.json()["phone"] == phone
        order_ids.add(response.json()["id"])
    assert len(order_ids) == 2
    assert _order_counts(database_path) == (2, 2)


@pytest.mark.parametrize("authorization", [None, "Bearer invalid"])
def test_order_endpoints_require_authentication(
    client: TestClient, authorization: str | None
) -> None:
    """Для работы с заказами нужен токен доступа."""
    headers = {"Authorization": authorization} if authorization else {}
    for response in (
        client.post(ORDERS, headers=headers, json=DELIVERY),
        client.get(ORDERS, headers=headers),
        client.get(f"{ORDERS}/1", headers=headers),
    ):
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"


def test_checkout_requires_all_delivery_fields(
    client: TestClient, headers: dict[str, str]
) -> None:
    """Для оформления нужны все поля доставки."""
    response = client.post(ORDERS, headers=headers, json={})
    assert response.status_code == 422
    missing = {error["loc"][-1] for error in response.json()["detail"]}
    assert missing == set(DELIVERY)


@pytest.mark.parametrize(
    "changes",
    [
        {"recipient_name": "  "},
        {"delivery_address": "\t"},
        {"delivery_address": "Адрес\x00"},
        {"phone": "123"},
        {"phone": "+123 (45)-6"},
        {"phone": "+1234567890123456"},
        {"phone": "invalid1234567"},
        {"phone": 79000000000},
        {"user_id": 2},
        {"cart_id": 2},
        {"items": []},
        {"total_price": 0},
    ],
)
def test_invalid_checkout_preserves_cart(
    client: TestClient,
    headers: dict[str, str],
    database_path: Path,
    filled_cart: dict,
    changes: dict,
) -> None:
    """Ошибки в данных заказа не меняют корзину."""
    response = client.post(
        ORDERS, headers=headers, json={**DELIVERY, **changes}
    )
    assert response.status_code == 422
    assert _order_counts(database_path) == (0, 0)
    assert client.get(CART, headers=headers).json() == filled_cart


@pytest.mark.usefixtures("products")
def test_history_paginates_orders_before_loading_their_items(
    client: TestClient,
    headers: dict[str, str],
    user: dict,
    database_path: Path,
) -> None:
    """Размер страницы ограничивает число заказов, а не их позиций."""
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executemany(
            "INSERT INTO orders "
            "(id, user_id, recipient_name, phone, "
            "delivery_address, created_at) "
            "VALUES (?, ?, 'Имя', '1234567', 'Адрес', '2026-03-01 10:00:00')",
            [(i, user["id"]) for i in range(1, 23)],
        )
        db.execute(
            "UPDATE orders SET created_at = ? WHERE id = 1",
            ("2026-03-02 10:00:00",),
        )
        db.executemany(
            "INSERT INTO order_items "
            "(order_id, product_id, quantity, unit_price, product_name) "
            "VALUES (?, ?, ?, 100, 'Сохранённое название')",
            [
                (order_id, product_id, order_id)
                for order_id in range(1, 23)
                for product_id in (2, 1)
            ],
        )

    first = client.get(ORDERS, headers=headers)
    assert first.status_code == 200
    assert [row["id"] for row in first.json()] == [1, *range(22, 3, -1)]
    for row in first.json():
        assert row["total_price"] == 200 * row["id"]
        assert datetime.fromisoformat(row["created_at"]).tzinfo == UTC
    last = client.get(
        ORDERS, headers=headers, params={"limit": 100, "offset": 20}
    )
    assert [row["id"] for row in last.json()] == [3, 2]
    beyond = client.get(ORDERS, headers=headers, params={"offset": 22})
    assert beyond.status_code == 200 and beyond.json() == []
    detail = client.get(f"{ORDERS}/22", headers=headers).json()
    assert [item["product_id"] for item in detail["items"]] == [1, 2]
    assert detail["total_price"] == 4400


@pytest.mark.parametrize(
    "params", [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"offset": 2**63}]
)
def test_invalid_order_pagination(
    client: TestClient, headers: dict[str, str], params: dict
) -> None:
    """API отклоняет неверные параметры страницы заказов."""
    response = client.get(ORDERS, headers=headers, params=params)
    assert response.status_code == 422
    [param] = params
    assert response.json()["detail"][0]["loc"] == ["query", param]


@pytest.mark.parametrize("order_id", [0, -1, 2**63, "invalid"])
def test_invalid_order_id(
    client: TestClient, headers: dict[str, str], order_id: int | str
) -> None:
    """API указывает на ошибку в ID заказа."""
    response = client.get(f"{ORDERS}/{order_id}", headers=headers)
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["path", "id"]


def test_orders_openapi(client: TestClient) -> None:
    """Проверяет описание оформления и чтения заказов в OpenAPI."""
    spec = client.get("/openapi.json").json()
    operation = spec["paths"][ORDERS]["post"]
    listing = spec["paths"][ORDERS]["get"]
    detail = spec["paths"][ORDERS + "/{id}"]["get"]
    for endpoint in (operation, listing, detail):
        assert endpoint["security"] == [{"HTTPBearer": []}]
    assert set(operation["responses"]) == {"201", "401", "409", "422"}
    assert set(listing["responses"]) == {"200", "401", "422"}
    assert set(detail["responses"]) == {"200", "401", "404", "422"}
    assert {param["name"] for param in listing["parameters"]} == {
        "limit", "offset",
    }
    schema = spec["components"]["schemas"]["OrderCreate"]
    assert set(schema["required"]) == set(DELIVERY)
    assert schema["additionalProperties"] is False
