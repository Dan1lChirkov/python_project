from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user, get_session
from app.api.errors import ACCESS_ERRORS
from app.models import User
from app.schemas.orders import OrderCreate, OrderResponse, OrderSummary
from app.schemas.pagination import Pagination
from app.services import orders

router = APIRouter(
    prefix="/orders",
    tags=["orders"],
    responses=ACCESS_ERRORS,
)


@router.get(
    "",
    response_model=list[OrderSummary],
    description=(
        "Возвращает заказы и их суммы на момент покупки. "
        "Сначала идут новые заказы."
    ),
)
async def list_orders(
    pagination: Annotated[Pagination, Query()],
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[OrderSummary]:
    """Возвращает историю заказов текущего пользователя."""
    return await orders.list_orders(session, user.id, pagination)


@router.get(
    "/{id}",
    response_model=OrderResponse,
    description="Возвращает состав заказа, итоговую сумму и данные доставки.",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Заказ не найден"}
    },
)
async def get_order(
    order_id: Annotated[int, Path(alias="id", ge=1, le=2**63 - 1)],
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> OrderResponse:
    """Показывает товары, сумму и данные доставки в заказе."""
    return await orders.get_order(session, user.id, order_id)


@router.post(
    "",
    response_model=OrderResponse,
    status_code=status.HTTP_201_CREATED,
    description=(
        "Оформляет заказ на все товары в корзине по текущим ценам "
        "и очищает корзину."
    ),
    responses={
        status.HTTP_409_CONFLICT: {
            "description": "Корзина пуста или содержит недоступные товары"
        }
    },
)
async def create_order(
    payload: OrderCreate,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> OrderResponse:
    """Оформляет заказ по корзине и данным доставки."""
    try:
        return await orders.create_order(session, user.id, payload)
    except orders.CheckoutConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
