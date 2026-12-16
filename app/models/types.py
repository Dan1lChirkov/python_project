from datetime import UTC, datetime

from sqlalchemy import DateTime, TypeDecorator
from sqlalchemy.engine import Dialect


class UTCDateTime(TypeDecorator[datetime]):
    """Приводит время к UTC, так как SQLite не сохраняет часовой пояс."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        """Переводит время в UTC и убирает часовой пояс перед записью."""
        if value is None:
            return None
        if value.utcoffset() is None:
            raise ValueError("A timezone-aware datetime is required")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        """Восстанавливает часовой пояс UTC при чтении из SQLite."""
        return value.replace(tzinfo=UTC) if value is not None else None
