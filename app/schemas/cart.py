from pydantic import BaseModel, ConfigDict, Field

from app.schemas.pagination import Pagination


class CartFilters(Pagination):
    model_config = ConfigDict(extra="forbid")

    category_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    product_id: int | None = Field(default=None, ge=1, le=2**63 - 1)


class CartItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: int = Field(strict=True, ge=1, le=2**63 - 1)


class CartItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    product_id: int
    quantity: int


class CartItemDetails(CartItemResponse):
    product_name: str
    category_id: int
    unit_price: int
    subtotal: int
    is_active: bool


class CartResponse(BaseModel):
    items: list[CartItemDetails]
    total_price: int
