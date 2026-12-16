from collections.abc import AsyncIterator, Sequence

from sqlalchemy import RowMapping, Select, delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Cart, CartItem, Product
from app.repositories.products import active_product_id
from app.schemas.cart import CartFilters


def _cart_id(user_id: int) -> Select[tuple[int]]:
    """Строит запрос для поиска корзины по владельцу."""
    return select(Cart.id).where(Cart.user_id == user_id)


def _cart_items(user_id: int) -> Select:
    """Связывает позиции корзины с текущими данными товаров."""
    return (
        select(
            CartItem.product_id,
            CartItem.quantity,
            Product.name.label("product_name"),
            Product.price.label("unit_price"),
            Product.category_id,
            Product.is_active,
        )
        .join(CartItem.product)
        .where(CartItem.cart_id == _cart_id(user_id).scalar_subquery())
    )


async def list_items(
    session: AsyncSession, user_id: int, filters: CartFilters | None = None
) -> Sequence[RowMapping]:
    """Возвращает страницу корзины или все позиции для заказа."""
    statement = _cart_items(user_id).order_by(CartItem.product_id)
    if filters is not None:
        if filters.category_id is not None:
            statement = statement.where(
                Product.category_id == filters.category_id
            )
        if filters.product_id is not None:
            statement = statement.where(
                CartItem.product_id == filters.product_id
            )
        statement = statement.limit(filters.limit).offset(filters.offset)
    return (await session.execute(statement)).mappings().all()


async def iter_amounts(
    session: AsyncSession, user_id: int
) -> AsyncIterator[tuple[int, int]]:
    """Читает цены и количество товаров порциями для расчёта суммы."""
    statement = _cart_items(user_id).with_only_columns(
        CartItem.quantity, Product.price
    )
    rows = await session.stream(statement.execution_options(yield_per=1000))
    async for quantity, unit_price in rows:
        yield quantity, unit_price


async def set_quantity(
    session: AsyncSession, user_id: int, product_id: int, quantity: int
) -> tuple[CartItem, bool] | None:
    """Задаёт количество товара и сообщает, создана ли новая позиция."""
    await session.execute(
        insert(Cart)
        .values(user_id=user_id)
        .on_conflict_do_nothing(index_elements=[Cart.user_id])
    )
    # После первой записи SQLite блокирует другие записи до конца транзакции.
    cart_id = await session.scalar(
        _cart_id(user_id).where(active_product_id(product_id).exists())
    )
    if cart_id is None:
        return None

    item = await session.get(CartItem, (cart_id, product_id))
    if item is None:
        item = CartItem(
            cart_id=cart_id, product_id=product_id, quantity=quantity
        )
        session.add(item)
        return item, True
    item.quantity = quantity
    return item, False


async def remove_item(
    session: AsyncSession, user_id: int, product_id: int
) -> bool:
    """Удаляет позицию из корзины владельца и сообщает об успехе."""
    statement = (
        delete(CartItem)
        .where(
            CartItem.cart_id == _cart_id(user_id).scalar_subquery(),
            CartItem.product_id == product_id,
        )
        .returning(CartItem.product_id)
    )
    return await session.scalar(statement) is not None


async def clear(session: AsyncSession, user_id: int) -> None:
    """Удаляет все позиции из корзины пользователя."""
    statement = delete(CartItem).where(
        CartItem.cart_id == _cart_id(user_id).scalar_subquery()
    )
    await session.execute(statement)
