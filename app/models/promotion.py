from datetime import datetime

from sqlalchemy import CheckConstraint, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.types import UTCDateTime


class Promotion(Base):
    __tablename__ = "promotions"
    __table_args__ = (
        CheckConstraint(
            "length(title) BETWEEN 1 AND 255 AND length(trim(title)) > 0",
            name="ck_promotions_title",
        ),
        CheckConstraint(
            "length(trim(description)) > 0", name="ck_promotions_description"
        ),
        CheckConstraint("starts_at < ends_at", name="ck_promotions_period"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text)
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime())
    ends_at: Mapped[datetime] = mapped_column(UTCDateTime())
