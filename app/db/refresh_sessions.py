import json
from hashlib import sha256

from pydantic import BaseModel, Field, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

REFRESH_SESSION_TTL_SECONDS = 7 * 24 * 60 * 60
_ROTATE_SESSION = """
local session = redis.call('GET', KEYS[1])
if session ~= ARGV[1] then
    return 0
end
if not redis.call('SET', KEYS[2], session, 'EX', ARGV[2], 'NX') then
    return 0
end
redis.call('DEL', KEYS[1])
return 1
"""


class RefreshStoreUnavailableError(Exception):
    pass


class RefreshSession(BaseModel):
    user_id: int = Field(strict=True, gt=0, le=2**63 - 1)
    session_version: int = Field(strict=True, ge=1)


def _session_key(token: str) -> str:
    """Формирует ключ Redis из хеша токена обновления."""
    digest = sha256(token.encode("utf-8")).hexdigest()
    return f"shop:refresh:{digest}"


async def store_refresh_session(
    client: Redis, token: str, user_id: int, session_version: int
) -> None:
    """Сохраняет сессию в Redis с ограниченным сроком действия."""
    session = {"user_id": user_id, "session_version": session_version}
    try:
        await client.set(
            _session_key(token),
            json.dumps(session),
            ex=REFRESH_SESSION_TTL_SECONDS,
        )
    except RedisError as exc:
        raise RefreshStoreUnavailableError from exc


async def read_refresh_session(
    client: Redis, token: str
) -> tuple[RefreshSession, bytes | str] | None:
    """Возвращает данные сессии и исходное значение для сверки."""
    try:
        value = await client.get(_session_key(token))
    except RedisError as exc:
        raise RefreshStoreUnavailableError from exc
    if value is None:
        return None
    try:
        return RefreshSession.model_validate_json(value), value
    except ValidationError:
        return None


async def rotate_refresh_session(
    client: Redis, old_token: str, new_token: str, expected_value: bytes | str
) -> bool:
    """Атомарно заменяет токен, если сессия не изменилась."""
    try:
        result = await client.eval(
            _ROTATE_SESSION,
            2,
            _session_key(old_token),
            _session_key(new_token),
            expected_value,
            REFRESH_SESSION_TTL_SECONDS,
        )
    except RedisError as exc:
        raise RefreshStoreUnavailableError from exc
    return result == 1
