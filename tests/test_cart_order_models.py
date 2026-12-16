from datetime import UTC

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Cart, CartItem, Order, OrderItem, Product, User

pytestmark = pytest.mark.anyio


@pytest.fixture
def buyer() -> User:
    """Создаёт модель покупателя для проверки связей."""
    return User(
        first_name="Иван",
        last_name="Иванов",
        login="buyer",
        password_hash="fixture",
    )


@pytest.fixture
def order(buyer: User) -> Order:
    """Готовит заказ с данными получателя."""
    return Order(
        user=buyer,
        recipient_name="Иван Иванов",
        phone="+70000000000",
        delivery_address="Тестовая улица, 1",
    )


@pytest.fixture
def order_item(db_product: Product) -> OrderItem:
    """Готовит позицию заказа с ценой и названием товара."""
    return OrderItem(
        product=db_product,
        product_name=db_product.name,
        unit_price=db_product.price,
        quantity=2,
    )


async def test_user_has_at_most_one_cart(
    session: AsyncSession, buyer: User
) -> None:
    """У покупателя может быть только одна корзина."""
    session.add_all([Cart(user=buyer), Cart(user=buyer)])
    with pytest.raises(IntegrityError, match="UNIQUE"):
        await session.flush()


async def test_cart_has_one_line_per_product(
    session: AsyncSession, buyer: User, db_product: Product
) -> None:
    """Товар занимает в корзине одну позицию."""
    cart = Cart(user=buyer)
    cart.items = [
        CartItem(product=db_product, quantity=1),
        CartItem(product=db_product, quantity=2),
    ]
    session.add(cart)
    with pytest.raises(IntegrityError, match="UNIQUE"):
        await session.flush()


@pytest.mark.parametrize("quantity", [0, -1, 1.5])
async def test_cart_quantity_is_a_positive_integer(
    session: AsyncSession,
    buyer: User,
    db_product: Product,
    quantity: int | float,
) -> None:
    """Количество в корзине должно быть целым и положительным."""
    session.add(
        CartItem(cart=Cart(user=buyer), product=db_product, quantity=quantity)
    )
    with pytest.raises(IntegrityError, match="ck_cart_items_quantity"):
        await session.flush()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("quantity", 0),
        ("quantity", -1),
        ("quantity", 1.5),
        ("unit_price", -1),
        ("unit_price", 5.5),
        ("product_name", "  "),
    ],
)
async def test_order_item_constraints(
    session: AsyncSession,
    order: Order,
    order_item: OrderItem,
    field: str,
    value: int | float | str,
) -> None:
    """База проверяет количество, цену и название в позиции заказа."""
    setattr(order_item, field, value)
    order.items = [order_item]
    session.add(order)
    with pytest.raises(IntegrityError, match=f"ck_order_items_{field}"):
        await session.flush()


@pytest.mark.parametrize(
    "field", ["recipient_name", "phone", "delivery_address"]
)
async def test_order_requires_delivery_details(
    session: AsyncSession, order: Order, field: str
) -> None:
    """База отклоняет заказ с пустыми данными доставки."""
    setattr(order, field, "  ")
    session.add(order)
    with pytest.raises(IntegrityError, match=f"ck_orders_{field}"):
        await session.flush()


async def test_cart_requires_existing_user(session: AsyncSession) -> None:
    """Корзину можно связать только с существующим пользователем."""
    session.add(Cart(user_id=999))
    with pytest.raises(IntegrityError, match="FOREIGN KEY"):
        await session.flush()


async def test_cart_requires_existing_product(
    session: AsyncSession, buyer: User
) -> None:
    """В корзину нельзя добавить несуществующий товар."""
    session.add(CartItem(cart=Cart(user=buyer), product_id=999, quantity=1))
    with pytest.raises(IntegrityError, match="FOREIGN KEY"):
        await session.flush()


async def test_order_requires_existing_user(session: AsyncSession) -> None:
    """Заказ должен ссылаться на существующего пользователя."""
    session.add(
        Order(
            user_id=999,
            recipient_name="Иван Иванов",
            phone="+70000000000",
            delivery_address="Тестовая улица, 1",
        )
    )
    with pytest.raises(IntegrityError, match="FOREIGN KEY"):
        await session.flush()


async def test_order_has_one_line_per_product(
    session: AsyncSession, order: Order, db_product: Product
) -> None:
    """В заказе нельзя дважды записать один товар."""
    order.items = [
        OrderItem(
            product=db_product,
            product_name=db_product.name,
            unit_price=db_product.price,
            quantity=quantity,
        )
        for quantity in (1, 2)
    ]
    session.add(order)
    with pytest.raises(IntegrityError, match="UNIQUE"):
        await session.flush()


async def test_order_requires_existing_product(
    session: AsyncSession, order: Order
) -> None:
    """Позиция заказа должна ссылаться на существующий товар."""
    order.items = [
        OrderItem(
            product_id=999, product_name="Книга", unit_price=0, quantity=1
        )
    ]
    session.add(order)
    with pytest.raises(IntegrityError, match="FOREIGN KEY"):
        await session.flush()


async def test_cart_and_order_use_separate_product_data(
    session: AsyncSession,
    buyer: User,
    db_product: Product,
    order: Order,
    order_item: OrderItem,
) -> None:
    """Заказ сохраняет цену и название после правок в каталоге."""
    cart = Cart(user=buyer, items=[CartItem(product=db_product, quantity=2)])
    order.items = [order_item]
    session.add_all([cart, order])
    await session.commit()

    cart_query = select(Cart).options(
        selectinload(Cart.user),
        selectinload(Cart.items).selectinload(CartItem.product),
    )
    saved_cart = (await session.scalars(cart_query)).one()
    assert saved_cart.user.login == "buyer"
    [line] = saved_cart.items
    assert line.quantity == 2
    line.product.name = "Второе издание"
    line.product.price = 19900
    line.product.is_active = False
    await session.commit()

    await session.execute(delete(Cart))
    await session.commit()
    assert await session.scalar(select(CartItem)) is None

    order_query = select(Order).options(
        selectinload(Order.user),
        selectinload(Order.items).selectinload(OrderItem.product),
    )
    saved_order = (await session.scalars(order_query)).one()
    assert saved_order.user.login == "buyer"
    assert saved_order.created_at.tzinfo == UTC
    assert saved_order.phone == "+70000000000"
    [purchase] = saved_order.items
    assert purchase.product_name == "Python"
    assert purchase.unit_price == 12500
    assert purchase.quantity == 2
    assert purchase.product.price == 19900
    assert purchase.product.is_active is False
