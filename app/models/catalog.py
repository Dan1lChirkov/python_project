from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base
from app.models.types import UTCDateTime
from app.models.user import User


class Category(Base):
    __tablename__ = "categories"
    __table_args__ = (
        UniqueConstraint("name", name="uq_categories_name"),
        CheckConstraint(
            "length(name) BETWEEN 1 AND 100 AND name = trim(name)",
            name="ck_categories_name",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    products: Mapped[list[Product]] = relationship(
        back_populates="category", lazy="raise"
    )


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint(
            "length(name) BETWEEN 1 AND 255 AND length(trim(name)) > 0",
            name="ck_products_name",
        ),
        CheckConstraint(
            "length(trim(description)) > 0", name="ck_products_description"
        ),
        # В SQLite столбец INTEGER может хранить и дробные значения.
        CheckConstraint(
            "typeof(price) = 'integer' AND price >= 0",
            name="ck_products_price",
        ),
        CheckConstraint("is_active IN (0, 1)", name="ck_products_is_active"),
        Index("ix_products_category_price", "category_id", "price"),
        Index("ix_products_price", "price"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"))
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text)
    price: Mapped[int]
    is_active: Mapped[bool] = mapped_column(server_default=true())
    category: Mapped[Category] = relationship(
        back_populates="products", lazy="raise"
    )
    reviews: Mapped[list[Review]] = relationship(
        back_populates="product", lazy="raise"
    )


class Review(Base):
    __tablename__ = "reviews"
    __table_args__ = (
        UniqueConstraint(
            "product_id", "user_id", name="uq_reviews_product_user"
        ),
        CheckConstraint("rating IN (1, 2, 3, 4, 5)", name="ck_reviews_rating"),
        CheckConstraint("length(trim(text)) > 0", name="ck_reviews_text"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    rating: Mapped[int]
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), server_default=func.current_timestamp()
    )
    product: Mapped[Product] = relationship(
        back_populates="reviews", lazy="raise"
    )
    author: Mapped[User] = relationship(lazy="raise")


class ProductView(Base):
    __tablename__ = "product_views"
    __table_args__ = (
        Index(
            "ix_product_views_user_viewed_at",
            "user_id",
            "viewed_at",
            "product_id",
        ),
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), primary_key=True
    )
    viewed_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), server_default=func.current_timestamp()
    )
    user: Mapped[User] = relationship(lazy="raise")
    product: Mapped[Product] = relationship(lazy="raise")
