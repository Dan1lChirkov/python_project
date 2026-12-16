from collections.abc import Sequence
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_session, require_admin
from app.api.errors import ADMIN_ERRORS
from app.models import Category
from app.schemas.categories import CategoryRequest, CategoryResponse
from app.schemas.pagination import Pagination
from app.services import categories

router = APIRouter(prefix="/categories", tags=["categories"])

WRITE_ERRORS = {
    **ADMIN_ERRORS,
    status.HTTP_409_CONFLICT: {
        "description": "Категория с таким названием уже существует"
    },
}


@router.get(
    "",
    response_model=list[CategoryResponse],
    description="Возвращает категории в порядке возрастания ID.",
)
async def list_categories(
    session: Annotated[AsyncSession, Depends(get_session)],
    pagination: Annotated[Pagination, Query()],
) -> Sequence[Category]:
    """Возвращает страницу категорий в порядке возрастания ID."""
    return await categories.list_categories(
        session, pagination.limit, pagination.offset
    )


@router.post(
    "",
    response_model=CategoryResponse,
    status_code=status.HTTP_201_CREATED,
    description="Создаёт категорию с уникальным названием.",
    dependencies=[Depends(require_admin)],
    responses=WRITE_ERRORS,
)
async def create_category(
    payload: CategoryRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Category:
    """Создаёт категорию по запросу администратора."""
    return await categories.create_category(session, payload.name)


@router.patch(
    "/{id}",
    response_model=CategoryResponse,
    description="Меняет название категории.",
    dependencies=[Depends(require_admin)],
    responses={
        **WRITE_ERRORS,
        status.HTTP_404_NOT_FOUND: {"description": "Категория не найдена"},
    },
)
async def rename_category(
    category_id: Annotated[int, Path(alias="id", ge=1, le=2**63 - 1)],
    payload: CategoryRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Category:
    """Меняет название категории по её ID."""
    return await categories.rename_category(session, category_id, payload.name)
