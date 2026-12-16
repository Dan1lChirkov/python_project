from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user, get_session
from app.api.errors import ACCESS_ERRORS
from app.models import CartItem, User
from app.schemas.cart import (
    CartFilters,
    CartItemRequest,
    CartItemResponse,
    CartResponse,
)
from app.services import cart

router = APIRouter(
    prefix="/cart",
    tags=["cart"],
    responses=ACCESS_ERRORS,
)

ProductId = Annotated[int, Path(ge=1, le=2**63 - 1)]


@router.get(
    "",
    response_model=CartResponse,
    description="Возвращает страницу товаров и общую стоимость всей корзины.",
)
async def get_cart(
    filters: Annotated[CartFilters, Query()],
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> CartResponse:
    """Возвращает страницу корзины и сумму по всем позициям."""
    return await cart.get_cart(session, user.id, filters)


@router.put(
    "/items/{product_id}",
    response_model=CartItemResponse,
    description="Задаёт итоговое количество товара в корзине.",
    responses={
        status.HTTP_201_CREATED: {
            "model": CartItemResponse,
            "description": "Товар добавлен в корзину",
        },
        status.HTTP_404_NOT_FOUND: {"description": "Товар не найден"},
    },
)
async def set_cart_item(
    product_id: ProductId,
    payload: CartItemRequest,
    response: Response,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> CartItem:
    """Задаёт количество товара и возвращает 201 для новой позиции."""
    item, created = await cart.set_cart_item(
        session, user.id, product_id, payload.quantity
    )
    if created:
        response.status_code = status.HTTP_201_CREATED
    return item


@router.delete(
    "/items/{product_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    description="Удаляет товар из корзины, даже если он снят с продажи.",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Товара нет в корзине"}
    },
)
async def remove_cart_item(
    product_id: ProductId,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Удаляет позицию из корзины текущего пользователя."""
    await cart.remove_cart_item(session, user.id, product_id)
