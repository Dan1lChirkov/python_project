from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import transaction
from app.models import Order, OrderItem
from app.repositories import cart, orders
from app.schemas.orders import (
    OrderCreate,
    OrderItemResponse,
    OrderResponse,
    OrderSummary,
)
from app.schemas.pagination import Pagination
from app.services.cart import subtotal
from app.services.errors import ResourceNotFoundError


class CheckoutConflictError(Exception):
    pass


async def list_orders(
    session: AsyncSession, user_id: int, pagination: Pagination
) -> list[OrderSummary]:
    """Считает итоговую сумму каждого заказа по ценам на момент покупки."""
    history = await orders.list_orders(session, user_id, pagination)
    return [
        OrderSummary(
            id=order.id,
            created_at=order.created_at,
            total_price=sum(
                subtotal(item.quantity, item.unit_price)
                for item in order.items
            ),
        )
        for order in history
    ]


async def get_order(
    session: AsyncSession, user_id: int, order_id: int
) -> OrderResponse:
    """Возвращает заказ только его владельцу."""
    order = await orders.get(session, user_id, order_id)
    if order is None:
        raise ResourceNotFoundError("Order not found")
    return _order_response(order)


def _order_response(order: Order) -> OrderResponse:
    """Собирает данные заказа и рассчитывает стоимость позиций."""
    items = [
        OrderItemResponse(
            product_id=item.product_id,
            product_name=item.product_name,
            quantity=item.quantity,
            unit_price=item.unit_price,
            subtotal=subtotal(item.quantity, item.unit_price),
        )
        for item in order.items
    ]
    return OrderResponse(
        id=order.id,
        recipient_name=order.recipient_name,
        phone=order.phone,
        delivery_address=order.delivery_address,
        created_at=order.created_at,
        items=items,
        total_price=sum(item.subtotal for item in items),
    )


async def create_order(
    session: AsyncSession, user_id: int, payload: OrderCreate
) -> OrderResponse:
    """Оформляет заказ и очищает корзину в одной транзакции."""
    async with transaction(session):
        # Сначала записываем заказ, чтобы второй запрос дождался
        # завершения транзакции и увидел уже пустую корзину.
        order = Order(user_id=user_id, items=[], **payload.model_dump())
        await orders.create(session, order)

        rows = await cart.list_items(session, user_id)
        if not rows:
            raise CheckoutConflictError("Cart is empty")
        if any(not row["is_active"] for row in rows):
            raise CheckoutConflictError("Cart contains unavailable products")

        items = [
            OrderItem(
                product_id=row["product_id"],
                product_name=row["product_name"],
                quantity=row["quantity"],
                unit_price=row["unit_price"],
            )
            for row in rows
        ]
        await orders.add_items(session, order, items)
        await cart.clear(session, user_id)
        return _order_response(order)
