from typing import Annotated, Self, TypedDict

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
    with_config,
)

from app.schemas.pagination import Pagination

ProductName = Annotated[
    str, Field(min_length=1, max_length=255, pattern=r"^[^\x00]+$")
]
Description = Annotated[str, Field(min_length=1, pattern=r"^[^\x00]+$")]
CategoryId = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
Price = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]


class ProductCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: ProductName
    description: Description
    category_id: CategoryId
    price: Price


@with_config(
    extra="forbid",
    str_strip_whitespace=True,
    json_schema_extra={"minProperties": 1},
)
class ProductUpdate(TypedDict, total=False):
    """В PATCH можно пропускать поля, но нельзя передавать null."""

    name: ProductName
    description: Description
    category_id: CategoryId
    price: Price


def _require_changes(changes: ProductUpdate) -> ProductUpdate:
    """Отклоняет запрос без полей для изменения товара."""
    if not changes:
        raise ValueError("Provide at least one product field")
    return changes


ProductPatch = Annotated[ProductUpdate, AfterValidator(_require_changes)]


class ProductResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str
    category_id: int
    price: int
    is_active: bool


class CatalogProduct(ProductResponse):
    rating: float | None = Field(ge=1, le=5)


class ProductViewResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    product_id: int
    viewed_at: AwareDatetime


class ViewHistoryItem(ProductViewResponse):
    product_name: str
    category_id: int
    price: int
    is_active: bool


class ProductFilters(Pagination):
    model_config = ConfigDict(extra="forbid")

    category_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    min_price: int | None = Field(default=None, ge=0, le=2**63 - 1)
    max_price: int | None = Field(default=None, ge=0, le=2**63 - 1)
    min_rating: float | None = Field(
        default=None, ge=1, le=5, allow_inf_nan=False
    )

    @model_validator(mode="after")
    def validate_price_range(self) -> Self:
        """Проверяет, что минимальная цена не выше максимальной."""
        if (
            self.min_price is not None
            and self.max_price is not None
            and self.min_price > self.max_price
        ):
            raise ValueError("min_price must not exceed max_price")
        return self
