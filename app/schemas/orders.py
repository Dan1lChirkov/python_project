from typing import Annotated

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)

DeliveryText = Annotated[str, Field(min_length=1, pattern=r"^[^\x00]+$")]


class OrderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    recipient_name: DeliveryText
    phone: str = Field(pattern=r"^\+?[0-9 ()-]+$")
    delivery_address: DeliveryText

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        """Проверяет, что номер содержит от 7 до 15 цифр."""
        if not 7 <= sum(char.isdigit() for char in value) <= 15:
            raise ValueError("Phone number must contain 7 to 15 digits")
        return value


class OrderItemResponse(BaseModel):
    product_id: int
    product_name: str
    quantity: int
    unit_price: int
    subtotal: int


class OrderSummary(BaseModel):
    id: int
    created_at: AwareDatetime
    total_price: int


class OrderResponse(OrderSummary):
    recipient_name: str
    phone: str
    delivery_address: str
    items: list[OrderItemResponse]
