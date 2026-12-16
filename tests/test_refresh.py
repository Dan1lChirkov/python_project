from __future__ import annotations

import sqlite3
from asyncio import Barrier
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError

if TYPE_CHECKING:
    from conftest import RedisStub

REFRESH_PATH = "/api/v1/auth/refresh"


def test_refresh_works_after_access_token_expiry(
    client: TestClient, user: dict, account_credentials: dict[str, str]
) -> None:
    """Токены можно обновить, даже когда токен доступа уже истёк."""
    with patch("app.core.security.datetime") as clock:
        clock.now.return_value = datetime.now(UTC) - timedelta(minutes=16)
        login = client.post("/api/v1/auth/login", json=account_credentials)
    assert login.status_code == 200
    tokens = login.json()
    expired = client.get(
        "/api/v1/me",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert expired.status_code == 401

    refreshed = client.post(
        REFRESH_PATH, json={"refresh_token": tokens["refresh_token"]}
    )
    assert refreshed.status_code == 200
    token = refreshed.json()["access_token"]
    profile = client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert profile.status_code == 200 and profile.json() == user


def test_refresh_rotates_tokens_and_restarts_ttl(
    client: TestClient, redis_sessions: RedisStub, issued_tokens: dict
) -> None:
    """Новая пара токенов заменяет старую и продлевает сессию."""
    redis_sessions.now = 604799
    payload = {"refresh_token": issued_tokens["refresh_token"]}
    response = client.post(REFRESH_PATH, json=payload)

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    new_tokens = response.json()
    assert set(new_tokens) == set(issued_tokens)
    assert new_tokens["access_token"] != issued_tokens["access_token"]
    assert new_tokens["refresh_token"] != issued_tokens["refresh_token"]
    assert list(redis_sessions.sessions.values())[0][1] == 604799 + 604800
    response = client.get(
        "/api/v1/me",
        headers={"Authorization": f"Bearer {new_tokens['access_token']}"},
    )
    assert response.status_code == 200
    assert response.json()["login"] == "new.buyer"

    rejected = client.post(REFRESH_PATH, json=payload)
    assert rejected.status_code == 401
    assert rejected.json() == {"detail": "Invalid or expired refresh token"}
    assert len(redis_sessions.sessions) == 1
    repeated = client.post(
        REFRESH_PATH, json={"refresh_token": new_tokens["refresh_token"]}
    )
    assert repeated.status_code == 200


def test_refresh_rejects_an_expired_session(
    client: TestClient, redis_sessions: RedisStub, issued_tokens: dict,
    redis_command: AsyncMock,
) -> None:
    """Сессию нельзя продлить после истечения срока действия."""
    redis_sessions.now = 604800
    redis_command.reset_mock()
    response = client.post(
        REFRESH_PATH, json={"refresh_token": issued_tokens["refresh_token"]}
    )

    assert response.status_code == 401
    assert [call.args[0] for call in redis_command.await_args_list] == ["GET"]


def test_refresh_accepts_only_one_parallel_request(
    client: TestClient, redis_sessions: RedisStub, issued_tokens: dict
) -> None:
    """Из двух одновременных запросов обновления проходит один."""
    redis_sessions.read_barrier = Barrier(2)
    payload = {"refresh_token": issued_tokens["refresh_token"]}
    with ThreadPoolExecutor(2) as executor:
        attempts = [
            executor.submit(client.post, REFRESH_PATH, json=payload)
            for _ in range(2)
        ]
        statuses = sorted(
            attempt.result(timeout=10).status_code for attempt in attempts
        )

    assert statuses == [200, 401]
    assert len(redis_sessions.sessions) == 1


@pytest.mark.parametrize(
    "statement", ["UPDATE users SET session_version = 2", "DELETE FROM users"]
)
def test_refresh_requires_an_active_user_session(
    client: TestClient, database_path: Path, issued_tokens: dict,
    redis_command: AsyncMock, statement: str,
) -> None:
    """Для обновления токенов нужна действующая сессия пользователя."""
    with closing(sqlite3.connect(database_path)) as connection, connection:
        connection.execute(statement)
    redis_command.reset_mock()
    response = client.post(
        REFRESH_PATH, json={"refresh_token": issued_tokens["refresh_token"]}
    )

    assert response.status_code == 401
    assert [call.args[0] for call in redis_command.await_args_list] == ["GET"]


def test_refresh_keeps_the_old_token_when_rotation_fails(
    client: TestClient, redis_sessions: RedisStub, issued_tokens: dict
) -> None:
    """После сбоя замены старый токен можно использовать повторно."""
    payload = {"refresh_token": issued_tokens["refresh_token"]}
    redis_sessions.fail_rotation = True
    response = client.post(REFRESH_PATH, json=payload)

    assert response.status_code == 503
    assert response.json() == {"detail": "Refresh session store unavailable"}
    redis_sessions.fail_rotation = False
    assert client.post(REFRESH_PATH, json=payload).status_code == 200


def test_refresh_rejects_access_token_without_consuming_the_session(
    client: TestClient, issued_tokens: dict
) -> None:
    """После отказа по токену доступа токен обновления ещё действует."""
    rejected = client.post(
        REFRESH_PATH, json={"refresh_token": issued_tokens["access_token"]}
    )
    assert rejected.status_code == 401
    renewed = client.post(
        REFRESH_PATH, json={"refresh_token": issued_tokens["refresh_token"]}
    )
    assert renewed.status_code == 200


@pytest.mark.parametrize("length", [1, 512])
def test_unknown_refresh_token_with_valid_length(
    client: TestClient, redis_command: AsyncMock, length: int
) -> None:
    """API отклоняет неизвестный токен даже при допустимой длине."""
    response = client.post(REFRESH_PATH, json={"refresh_token": "x" * length})
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid or expired refresh token"}
    redis_command.assert_awaited_once()


def test_refresh_returns_503_when_read_fails(
    client: TestClient, redis_command: AsyncMock
) -> None:
    """При сбое чтения сессии API возвращает 503."""
    redis_command.side_effect = RedisConnectionError("read unavailable")
    response = client.post(REFRESH_PATH, json={"refresh_token": "unknown"})
    assert response.status_code == 503
    assert response.json() == {"detail": "Refresh session store unavailable"}
    redis_command.assert_awaited_once()


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"refresh_token": ""},
        {"refresh_token": "x" * 513},
        {"refresh_token": "synthetic-refresh-token", "extra": True},
    ],
)
def test_refresh_validation_excludes_inputs(
    client: TestClient, redis_command: AsyncMock, payload: dict
) -> None:
    """Ошибка валидации не раскрывает токен обновления."""
    response = client.post(REFRESH_PATH, json=payload)
    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert set(error) == {"loc", "msg", "type"}
    if payload.get("refresh_token"):
        assert payload["refresh_token"] not in response.text
    redis_command.assert_not_awaited()


def test_openapi_documents_refresh(client: TestClient) -> None:
    """Проверяет описание обновления токенов в OpenAPI."""
    response = client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    operation = spec["paths"][REFRESH_PATH]["post"]
    assert set(operation["responses"]) == {"200", "401", "422", "503"}
    schema = spec["components"]["schemas"]["RefreshRequest"]
    assert schema["required"] == ["refresh_token"]
    assert schema["properties"]["refresh_token"]["writeOnly"]
