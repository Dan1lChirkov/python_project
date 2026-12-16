from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.errors import (
    handle_category_conflict,
    handle_not_found,
    handle_refresh_store_error,
    handle_validation_error,
)
from app.api.router import router
from app.core.config import Settings, settings
from app.db.refresh_sessions import RefreshStoreUnavailableError
from app.db.session import create_database_engine
from app.services.categories import CategoryNameConflictError
from app.services.errors import ResourceNotFoundError


def create_app(config: Settings = settings) -> FastAPI:
    """Создаёт приложение с маршрутами и обработчиками ошибок."""
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Управляет подключениями к SQLite и Redis во время работы API."""
        if config.jwt_secret is None:
            raise RuntimeError("Set SHOP_JWT_SECRET before starting the API")

        async with Redis.from_url(
            config.redis_url.get_secret_value(),
            socket_connect_timeout=2,
            socket_timeout=2,
        ) as redis:
            engine = create_database_engine(config.database_path)
            app.state.session_factory = async_sessionmaker(
                engine, expire_on_commit=False
            )
            app.state.redis = redis
            app.state.jwt_secret = config.jwt_secret
            try:
                yield
            finally:
                await engine.dispose()

    app = FastAPI(title=config.app_name, lifespan=lifespan)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(ResourceNotFoundError, handle_not_found)
    app.add_exception_handler(
        CategoryNameConflictError, handle_category_conflict
    )
    app.add_exception_handler(
        RefreshStoreUnavailableError, handle_refresh_store_error
    )
    app.include_router(router, prefix=config.api_prefix)
    return app


app = create_app()
