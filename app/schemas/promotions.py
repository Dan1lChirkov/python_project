import re
from datetime import UTC, datetime
from typing import Annotated, Self, TypedDict

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
    with_config,
)

from app.schemas.pagination import Pagination

INVALID_PERIOD = "ends_at must be later than starts_at"


def _parse_timestamp(value: object) -> datetime:
    """Проверяет дату с часовым поясом и переводит её в UTC."""
    if isinstance(value, str):
        # Без проверки fromisoformat примет +03:60 за +04:00.
        if re.search(r"[+-]\d{2}(?::?\d{2})?:?[6-9]\d", value):
            raise ValueError("Invalid UTC offset")
        try:
            value = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("Invalid ISO 8601 timestamp") from exc
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Provide an ISO 8601 timestamp with a timezone")
    try:
        return value.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError("Timestamp is outside the UTC range") from exc


Timestamp = Annotated[AwareDatetime, BeforeValidator(_parse_timestamp)]
Title = Annotated[
    str, Field(min_length=1, max_length=255, pattern=r"^[^\x00]+$")
]
Description = Annotated[str, Field(min_length=1, pattern=r"^[^\x00]+$")]


class PromotionFilters(Pagination):
    model_config = ConfigDict(extra="forbid")

    include_inactive: bool = Field(
        default=False,
        description="Включить прошедшие и будущие акции (для администратора).",
    )


class PromotionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: Title
    description: Description
    starts_at: Timestamp
    ends_at: Timestamp

    @model_validator(mode="after")
    def validate_period(self) -> Self:
        """Проверяет, что акция заканчивается позже начала."""
        if self.starts_at >= self.ends_at:
            raise ValueError(INVALID_PERIOD)
        return self


@with_config(
    extra="forbid",
    str_strip_whitespace=True,
    json_schema_extra={"minProperties": 1},
)
class PromotionUpdate(TypedDict, total=False):
    title: Title
    description: Description
    starts_at: Timestamp
    ends_at: Timestamp


def _require_changes(changes: PromotionUpdate) -> PromotionUpdate:
    """Отклоняет запрос без полей для изменения акции."""
    if not changes:
        raise ValueError("Provide at least one promotion field")
    return changes


PromotionPatch = Annotated[PromotionUpdate, AfterValidator(_require_changes)]


class PromotionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    description: str
    starts_at: AwareDatetime
    ends_at: AwareDatetime
