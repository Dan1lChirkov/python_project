from collections.abc import Sequence

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, selectinload

from app.models import Order, OrderItem
from app.schemas.pagination import Pagination


def _orders_for_user(user_id: int) -> Select[tuple[Order]]:
    """Ограничивает выборку заказами одного пользователя."""
    return select(Order).where(Order.user_id == user_id)


async def list_orders(
    session: AsyncSession, user_id: int, pagination: Pagination
) -> Sequence[Order]:
    """Выбирает заказы с ценами и количеством товаров для подсчёта сумм."""
    statement = (
        _orders_for_user(user_id)
        .options(
            load_only(Order.id, Order.created_at),
            selectinload(Order.items).load_only(
                OrderItem.quantity, OrderItem.unit_price
            ),
        )
        .order_by(Order.created_at.desc(), Order.id.desc())
        .limit(pagination.limit)
        .offset(pagination.offset)
    )
    return (await session.scalars(statement)).all()


async def get(
    session: AsyncSession, user_id: int, order_id: int
) -> Order | None:
    """Загружает заказ с позициями, если он принадлежит пользователю."""
    statement = (
        _orders_for_user(user_id)
        .where(Order.id == order_id)
        .options(selectinload(Order.items))
    )
    return await session.scalar(statement)


async def create(session: AsyncSession, order: Order) -> None:
    """Записывает заказ и получает его ID до сохранения позиций."""
    session.add(order)
    await session.flush()


async def add_items(
    session: AsyncSession, order: Order, items: list[OrderItem]
) -> None:
    """Записывает купленные товары в состав заказа."""
    order.items = items
    await session.flush()
