from fastapi import Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.db.refresh_sessions import RefreshStoreUnavailableError
from app.services.categories import CategoryNameConflictError
from app.services.errors import ResourceNotFoundError

REFRESH_STORE_UNAVAILABLE_DETAIL = "Refresh session store unavailable"
CATEGORY_NAME_CONFLICT_DETAIL = "Category name already exists"
ACCESS_ERRORS = {
    status.HTTP_401_UNAUTHORIZED: {
        "description": "Токен доступа отсутствует или недействителен"
    }
}
ADMIN_ERRORS = {
    **ACCESS_ERRORS,
    status.HTTP_403_FORBIDDEN: {"description": "Нужны права администратора"},
}


async def handle_not_found(
    _request: Request, exc: ResourceNotFoundError
) -> JSONResponse:
    """Возвращает ошибку 404, если запись не найдена."""
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND, content={"detail": str(exc)}
    )


async def handle_category_conflict(
    _request: Request, _exc: CategoryNameConflictError
) -> JSONResponse:
    """Возвращает ошибку 409, если имя категории уже занято."""
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={"detail": CATEGORY_NAME_CONFLICT_DETAIL},
    )


async def handle_refresh_store_error(
    _request: Request, _exc: RefreshStoreUnavailableError
) -> JSONResponse:
    """Возвращает ошибку 503 при сбое хранилища сессий."""
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": REFRESH_STORE_UNAVAILABLE_DETAIL},
    )


async def handle_validation_error(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Возвращает ошибки валидации без значений из запроса."""
    detail = [
        {key: error[key] for key in ("loc", "msg", "type")}
        for error in exc.errors()
    ]
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"detail": detail},
    )
