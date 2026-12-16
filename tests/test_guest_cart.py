import pytest
from fastapi.testclient import TestClient

CART = "/api/v1/cart"
ITEMS = f"{CART}/items"


@pytest.mark.usefixtures("products")
@pytest.mark.parametrize(
    ("existing_quantity", "first_status"), [(0, 201), (2, 200)]
)
def test_guest_cart_retry_uses_the_saved_target_quantity(
    client: TestClient,
    headers: dict[str, str],
    user: dict,
    account_credentials: dict[str, str],
    existing_quantity: int,
    first_status: int,
) -> None:
    """Повторный перенос не увеличивает количество товара дважды."""
    other = client.put(f"{ITEMS}/2", headers=headers, json={"quantity": 4})
    assert other.status_code == 201
    if existing_quantity:
        added = client.put(
            f"{ITEMS}/1", headers=headers, json={"quantity": existing_quantity}
        )
        assert added.status_code == 201

    lookup = client.get(CART, headers=headers, params={"product_id": 1})
    assert lookup.status_code == 200
    rows = lookup.json()["items"]
    current = rows[0]["quantity"] if rows else 0
    target = current + 3
    first = client.put(
        f"{ITEMS}/1", headers=headers, json={"quantity": target}
    )
    assert first.status_code == first_status

    # Ответ потерялся. После входа повторяем запрос с тем же количеством.
    login = client.post("/api/v1/auth/login", json=account_credentials)
    assert login.status_code == 200
    new_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    profile = client.get("/api/v1/me", headers=new_headers)
    assert profile.status_code == 200 and profile.json()["id"] == user["id"]
    retry = client.put(
        f"{ITEMS}/1", headers=new_headers, json={"quantity": target}
    )
    assert retry.status_code == 200
    assert retry.json() == {"product_id": 1, "quantity": existing_quantity + 3}

    cart = client.get(CART, headers=new_headers).json()
    assert [(row["product_id"], row["quantity"]) for row in cart["items"]] == [
        (1, existing_quantity + 3),
        (2, 4),
    ]
    assert cart["total_price"] == (existing_quantity + 3) * 1500 + 4 * 200


@pytest.mark.usefixtures("products")
def test_only_confirmed_guest_items_are_removed(
    client: TestClient, headers: dict[str, str]
) -> None:
    """Из гостевой корзины удаляются только подтверждённые позиции."""
    pending = {1: 3, 3: 1, 2: 2}
    statuses = {}
    for product_id, target in list(pending.items()):
        result = client.put(
            f"{ITEMS}/{product_id}", headers=headers, json={"quantity": target}
        )
        statuses[product_id] = result.status_code
        if result.status_code in (200, 201):
            assert result.json() == {
                "product_id": product_id, "quantity": target,
            }
            del pending[product_id]

    assert statuses == {1: 201, 3: 404, 2: 201}
    assert pending == {3: 1}
    saved = client.get(CART, headers=headers).json()
    assert [row["product_id"] for row in saved["items"]] == [1, 2]
    assert saved["total_price"] == 4900


@pytest.mark.usefixtures("large_cart")
def test_guest_merge_finds_a_product_beyond_the_first_page(
    client: TestClient, headers: dict[str, str]
) -> None:
    """Перенос учитывает товар и за пределами первой страницы."""
    page = client.get(CART, headers=headers).json()
    assert len(page["items"]) == 20
    assert all(row["product_id"] != 22 for row in page["items"])
    lookup = client.get(CART, params={"product_id": 22}, headers=headers)
    [item] = lookup.json()["items"]
    assert item["product_id"] == 22
    update = client.put(
        f"{ITEMS}/22", headers=headers, json={"quantity": item["quantity"] + 3}
    )
    assert update.status_code == 200
    assert update.json() == {"product_id": 22, "quantity": 5}
    result = client.get(CART, headers=headers).json()
    assert result["total_price"] == page["total_price"] + 3 * 100
