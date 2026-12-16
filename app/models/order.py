from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base
from app.models.catalog import Product
from app.models.types import UTCDateTime
from app.models.user import User


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint(
            "length(trim(recipient_name)) > 0", name="ck_orders_recipient_name"
        ),
        CheckConstraint("length(trim(phone)) > 0", name="ck_orders_phone"),
        CheckConstraint(
            "length(trim(delivery_address)) > 0",
            name="ck_orders_delivery_address",
        ),
        Index("ix_orders_user_created_at", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    recipient_name: Mapped[str] = mapped_column(Text)
    phone: Mapped[str] = mapped_column(String)
    delivery_address: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), server_default=func.current_timestamp()
    )
    user: Mapped[User] = relationship(lazy="raise")
    items: Mapped[list[OrderItem]] = relationship(
        back_populates="order",
        order_by=lambda: OrderItem.product_id,
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint(
            "typeof(quantity) = 'integer' AND quantity > 0",
            name="ck_order_items_quantity",
        ),
        CheckConstraint(
            "typeof(unit_price) = 'integer' AND unit_price >= 0",
            name="ck_order_items_unit_price",
        ),
        CheckConstraint(
            "length(product_name) BETWEEN 1 AND 255 "
            "AND length(trim(product_name)) > 0",
            name="ck_order_items_product_name",
        ),
    )

    order_id: Mapped[int] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), primary_key=True
    )
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id"), primary_key=True
    )
    quantity: Mapped[int]
    # Фиксируем название и цену на момент покупки.
    product_name: Mapped[str] = mapped_column(String(255))
    unit_price: Mapped[int]
    order: Mapped[Order] = relationship(back_populates="items", lazy="raise")
    product: Mapped[Product] = relationship(lazy="raise")
