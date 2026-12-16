from os import getenv
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    app_name: str = "Интернет-магазин"
    api_prefix: str = "/api/v1"
    database_path: Path = Field(
        default_factory=lambda: Path(
            getenv("SHOP_DATABASE_PATH", "shop.sqlite3")
        )
    )
    jwt_secret: SecretStr | None = Field(
        default_factory=lambda: getenv("SHOP_JWT_SECRET"),
        min_length=32,
        validate_default=True,
    )
    redis_url: SecretStr = Field(
        default_factory=lambda: SecretStr(
            getenv("SHOP_REDIS_URL", "redis://127.0.0.1:6379/0")
        )
    )


settings = Settings()
