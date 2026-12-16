from collections.abc import Sequence
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Path,
    Query,
    Response,
    status,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user, get_session, require_admin
from app.api.errors import ACCESS_ERRORS, ADMIN_ERRORS
from app.models import Product, ProductView, Review, User
from app.schemas.pagination import Pagination
from app.schemas.products import (
    CatalogProduct,
    ProductCreate,
    ProductFilters,
    ProductPatch,
    ProductResponse,
    ProductViewResponse,
)
from app.schemas.reviews import ReviewCreate, ReviewResponse
from app.services import product_views, products, reviews

router = APIRouter(prefix="/products", tags=["products"])

ProductId = Annotated[int, Path(alias="id", ge=1, le=2**63 - 1)]


@router.get(
    "",
    response_model=list[CatalogProduct],
    description=(
        "Возвращает доступные товары по возрастанию ID. "
        "Фильтры по цене и рейтингу включают граничные значения."
    ),
)
async def list_products(
    filters: Annotated[ProductFilters, Query()],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[CatalogProduct]:
    """Возвращает страницу каталога с учётом фильтров."""
    return await products.list_products(session, filters)


@router.get(
    "/{id}",
    response_model=CatalogProduct,
    description="Возвращает карточку товара с описанием и средним рейтингом.",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Товар не найден"}
    },
)
async def get_product(
    product_id: ProductId,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> CatalogProduct:
    """Возвращает карточку товара со средним рейтингом."""
    return await products.get_product(session, product_id)


@router.post(
    "/{id}/views",
    response_model=ProductViewResponse,
    description="Сохраняет время последнего просмотра товара пользователем.",
    responses={
        **ACCESS_ERRORS,
        status.HTTP_404_NOT_FOUND: {"description": "Товар не найден"},
    },
)
async def record_product_view(
    product_id: ProductId,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ProductView:
    """Отмечает просмотр товара текущим пользователем."""
    return await product_views.record_product_view(
        session, user.id, product_id
    )


@router.get(
    "/{id}/reviews",
    response_model=list[ReviewResponse],
    description="Возвращает отзывы о товаре от новых к старым.",
    responses={
        status.HTTP_404_NOT_FOUND: {"description": "Товар не найден"}
    },
)
async def list_reviews(
    product_id: ProductId,
    pagination: Annotated[Pagination, Query()],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Sequence[Review]:
    """Возвращает отзывы о товаре от новых к старым."""
    return await reviews.list_reviews(session, product_id, pagination)


@router.post(
    "/{id}/reviews",
    response_model=ReviewResponse,
    status_code=status.HTTP_201_CREATED,
    description=(
        "Публикует отзыв с оценкой. Каждый пользователь может оставить "
        "один отзыв на товар."
    ),
    responses={
        **ACCESS_ERRORS,
        status.HTTP_404_NOT_FOUND: {"description": "Товар не найден"},
        status.HTTP_409_CONFLICT: {
            "description": "Вы уже оставили отзыв на этот товар"
        },
    },
)
async def create_review(
    product_id: ProductId,
    payload: ReviewCreate,
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Review:
    """Публикует отзыв от имени текущего пользователя."""
    try:
        return await reviews.create_review(
            session, product_id, user.id, payload
        )
    except reviews.ReviewAlreadyExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Product already reviewed",
        ) from exc


@router.post(
    "",
    response_model=ProductResponse,
    status_code=status.HTTP_201_CREATED,
    description="Добавляет товар в выбранную категорию каталога.",
    dependencies=[Depends(require_admin)],
    responses={
        **ADMIN_ERRORS,
        status.HTTP_404_NOT_FOUND: {"description": "Категория не найдена"},
    },
)
async def create_product(
    payload: ProductCreate,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Product:
    """Добавляет товар в каталог."""
    return await products.create_product(session, payload)


@router.patch(
    "/{id}",
    response_model=ProductResponse,
    description="Обновляет только переданные поля товара.",
    dependencies=[Depends(require_admin)],
    responses={
        **ADMIN_ERRORS,
        status.HTTP_404_NOT_FOUND: {
            "description": "Товар недоступен или категория не найдена"
        },
    },
)
async def update_product(
    product_id: ProductId,
    payload: ProductPatch,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Product:
    """Обновляет только указанные поля товара."""
    return await products.update_product(session, product_id, payload)


@router.delete(
    "/{id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    description="Снимает товар с продажи, сохраняя отзывы и историю заказов.",
    dependencies=[Depends(require_admin)],
    responses={
        **ADMIN_ERRORS,
        status.HTTP_404_NOT_FOUND: {"description": "Товар не найден"},
    },
)
async def deactivate_product(
    product_id: ProductId,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Снимает товар с продажи, сохраняя историю покупок."""
    await products.deactivate_product(session, product_id)
