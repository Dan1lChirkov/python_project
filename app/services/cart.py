from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import transaction
from app.models import CartItem
from app.repositories import cart
from app.schemas.cart import CartFilters, CartItemDetails, CartResponse
from app.services.errors import ResourceNotFoundError


def subtotal(quantity: int, unit_price: int) -> int:
    """Считает стоимость позиции без ограничения в 64 бита."""
    return quantity * unit_price


async def get_cart(
    session: AsyncSession, user_id: int, filters: CartFilters
) -> CartResponse:
    """Возвращает позиции и общую сумму по одному снимку базы."""
    async with session.begin_nested():
        total_price = 0
        async for quantity, unit_price in cart.iter_amounts(session, user_id):
            total_price += subtotal(quantity, unit_price)
        rows = await cart.list_items(session, user_id, filters)

    items = [
        CartItemDetails(
            **row, subtotal=subtotal(row["quantity"], row["unit_price"])
        )
        for row in rows
    ]
    return CartResponse(items=items, total_price=total_price)


async def set_cart_item(
    session: AsyncSession, user_id: int, product_id: int, quantity: int
) -> tuple[CartItem, bool]:
    """Добавляет товар в корзину или заменяет его количество."""
    async with transaction(session):
        result = await cart.set_quantity(
            session, user_id, product_id, quantity
        )
        if result is None:
            raise ResourceNotFoundError("Product not found")
        return result


async def remove_cart_item(
    session: AsyncSession, user_id: int, product_id: int
) -> None:
    """Удаляет выбранную позицию из корзины пользователя."""
    async with transaction(session):
        if not await cart.remove_item(session, user_id, product_id):
            raise ResourceNotFoundError("Cart item not found")
