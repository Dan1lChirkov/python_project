import asyncio
import json
from http.client import HTTPConnection
from secrets import token_urlsafe
from typing import Any

import pytest


async def _request(
    http: HTTPConnection,
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: dict | None = None,
    expected: int = 200,
) -> Any:
    """Отправляет HTTP-запрос и проверяет код ответа."""
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    payload = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        payload = json.dumps(body).encode()

    def send() -> Any:
        """Отправляет запрос и разбирает ответ в формате JSON."""
        http.request(method, f"/api/v1{path}", body=payload, headers=headers)
        with http.getresponse() as response:
            assert response.status == expected, f"{method} {path}"
            return json.load(response)

    # Запускаем клиент в отдельном потоке, чтобы не блокировать Uvicorn.
    return await asyncio.to_thread(send)


async def _login(http: HTTPConnection, credentials: dict[str, str]) -> str:
    """Выполняет вход и возвращает токен доступа."""
    tokens = await _request(http, "POST", "/auth/login", body=credentials)
    return tokens["access_token"]


async def _create_product(http: HTTPConnection, admin: str) -> dict:
    """Создаёт категорию и товар от имени администратора."""
    category = await _request(
        http, "POST", "/categories", token=admin,
        body={"name": "Книги"}, expected=201,
    )
    product = {
        "category_id": category["id"],
        "name": "Основы Python",
        "description": "Учебник с упражнениями",
        "price": 12550,
    }
    created = await _request(
        http, "POST", "/products", token=admin, body=product, expected=201
    )
    assert created == {**product, "id": created["id"], "is_active": True}
    return created


@pytest.mark.anyio
async def test_purchase(
    admin_credentials: dict[str, str], http: HTTPConnection
) -> None:
    """Проверяет покупку от создания товара до очистки корзины."""
    admin = await _login(http, admin_credentials)
    product = await _create_product(http, admin)
    product_id = product["id"]

    credentials = {"login": "buyer", "password": token_urlsafe(24)}
    account = await _request(
        http, "POST", "/auth/register", expected=201,
        body={"first_name": "Иван", "last_name": "Петров", **credentials},
    )
    assert account["role"] == "user"
    buyer = await _login(http, credentials)
    assert await _request(http, "GET", "/me", token=buyer) == account

    path = f"/products/{product_id}"
    detail = await _request(http, "GET", path, token=buyer)
    assert detail == {**product, "rating": None}
    view = await _request(http, "POST", f"{path}/views", token=buyer)
    assert view["product_id"] == product_id

    final_quantity = 3
    for quantity, status in [(1, 201), (final_quantity, 200)]:
        item = await _request(
            http, "PUT", f"/cart/items/{product_id}", token=buyer,
            body={"quantity": quantity}, expected=status,
        )
        assert item == {"product_id": product_id, "quantity": quantity}
        cart = await _request(http, "GET", "/cart", token=buyer)
        [line] = cart["items"]
        assert line["product_id"] == product_id
        assert line["quantity"] == quantity
        assert line["unit_price"] == product["price"]
        assert line["subtotal"] == product["price"] * quantity
        assert cart["total_price"] == line["subtotal"]

    delivery = {
        "recipient_name": "Иван Петров",
        "phone": "+7 (900) 000-00-00",
        "delivery_address": "Москва, Тестовая улица, 1",
    }
    order = await _request(
        http, "POST", "/orders", token=buyer, body=delivery, expected=201
    )
    total = product["price"] * final_quantity
    assert order["total_price"] == total
    assert order["items"] == [
        {
            "product_id": product_id,
            "product_name": product["name"],
            "unit_price": product["price"],
            "quantity": final_quantity,
            "subtotal": total,
        }
    ]
    for field, value in delivery.items():
        assert order[field] == value

    orders = await _request(http, "GET", "/orders", token=buyer)
    assert orders == [
        {
            "id": order["id"],
            "created_at": order["created_at"],
            "total_price": total,
        }
    ]
    saved = await _request(http, "GET", f"/orders/{order['id']}", token=buyer)
    assert saved == order
    history = await _request(http, "GET", "/me/view-history", token=buyer)
    [viewed] = history
    assert viewed["product_id"] == product_id
    assert viewed["viewed_at"] == view["viewed_at"]
    empty = await _request(http, "GET", "/cart", token=buyer)
    assert empty == {"items": [], "total_price": 0}
