import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from unittest.mock import AsyncMock

import jwt
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from redis.exceptions import ConnectionError as RedisConnectionError

LOGIN_PATH = "/api/v1/auth/login"
PROFILE_PATH = "/api/v1/me"


def test_login_issues_tokens_and_opens_profile(
    client: TestClient,
    user: dict,
    account_credentials: dict[str, str],
    jwt_secret: SecretStr,
    redis_command: AsyncMock,
) -> None:
    """После входа токен доступа открывает профиль покупателя."""
    response = client.post(
        LOGIN_PATH, json={**account_credentials, "login": " NEW.BUYER "}
    )

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    tokens = response.json()
    assert set(tokens) == {
        "access_token", "refresh_token", "token_type", "expires_in",
    }
    assert tokens["expires_in"] == 900
    assert tokens["token_type"] == "bearer"
    claims = jwt.decode(
        tokens["access_token"], jwt_secret.get_secret_value(),
        algorithms=["HS256"],
    )
    assert claims["exp"] - claims["iat"] == 900
    redis_command.assert_awaited_once()
    command, key, value, expiry, ttl = redis_command.await_args.args
    digest = sha256(tokens["refresh_token"].encode()).hexdigest()
    assert (command, key, expiry, ttl) == (
        "SET", f"shop:refresh:{digest}", "EX", 604800,
    )
    assert json.loads(value) == {"user_id": user["id"], "session_version": 1}

    response = client.get(
        PROFILE_PATH,
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert response.status_code == 200 and response.json() == user

    response = client.get(
        PROFILE_PATH,
        headers={"Authorization": f"Bearer {tokens['refresh_token']}"},
    )
    assert response.status_code == 401


@pytest.mark.usefixtures("user")
@pytest.mark.parametrize(
    "override",
    [
        {"password": "x"},
        {"password": "wrong-password"},
        {"login": "other.buyer"},
    ],
)
def test_login_rejects_bad_credentials(
    client: TestClient,
    account_credentials: dict[str, str],
    redis_command: AsyncMock,
    override: dict[str, str],
) -> None:
    """Неверный логин или пароль не дают доступа к аккаунту."""
    payload = {**account_credentials, **override}
    response = client.post(LOGIN_PATH, json=payload)

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid login or password"}
    redis_command.assert_not_awaited()


@pytest.mark.parametrize(
    "override",
    [
        {"login": "ab"},
        {"login": "x" * 65},
        {"login": "not a login"},
        {"password": ""},
        {"password": "x" * 129},
        {"role": "admin"},
    ],
)
def test_login_validation_does_not_expose_password(
    client: TestClient,
    account_credentials: dict[str, str],
    redis_command: AsyncMock,
    override: dict[str, str],
) -> None:
    """Ошибки валидации при входе не раскрывают пароль."""
    payload = {**account_credentials, **override}
    response = client.post(LOGIN_PATH, json=payload)

    assert response.status_code == 422
    [error] = response.json()["detail"]
    [field] = override
    assert error["loc"] == ["body", field]
    assert set(error) == {"loc", "msg", "type"}
    if payload["password"]:
        assert payload["password"] not in response.text
    redis_command.assert_not_awaited()


def test_login_requires_both_credentials(client: TestClient) -> None:
    """Для входа нужны и логин, и пароль."""
    response = client.post(LOGIN_PATH, json={})
    assert response.status_code == 422
    errors = response.json()["detail"]
    assert {error["loc"][-1] for error in errors} == {"login", "password"}


def test_malformed_login_json_does_not_expose_password(
    client: TestClient, redis_command: AsyncMock
) -> None:
    """При ошибке разбора JSON пароль не попадает в ответ."""
    response = client.post(
        LOGIN_PATH,
        content='{"login":"buyer","password":"private-value"',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["type"] == "json_invalid"
    assert error["loc"][0] == "body"
    assert "private-value" not in response.text
    redis_command.assert_not_awaited()


@pytest.mark.usefixtures("user")
def test_login_redis_failure_returns_503(
    client: TestClient,
    account_credentials: dict[str, str],
    redis_command: AsyncMock,
) -> None:
    """При сбое Redis во время входа API возвращает 503."""
    redis_command.side_effect = RedisConnectionError("connection unavailable")
    response = client.post(LOGIN_PATH, json=account_credentials)

    assert response.status_code == 503
    assert response.json() == {"detail": "Refresh session store unavailable"}
    redis_command.assert_awaited_once()


@pytest.mark.parametrize(
    "authorization", [None, "Basic credentials", "Bearer bad"]
)
def test_profile_requires_access_token(
    client: TestClient, authorization: str | None
) -> None:
    """Для чтения профиля нужен токен доступа."""
    headers = {"Authorization": authorization} if authorization else {}
    response = client.get(PROFILE_PATH, headers=headers)

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize(
    ("overrides", "valid_signature"),
    [
        ({"exp": 1, "iat": 0}, True),
        ({"token_type": "refresh"}, True),
        ({"sub": "999"}, True),
        ({"session_version": True}, True),
        ({"session_version": 2}, True),
        ({}, False),
    ],
)
def test_profile_rejects_invalid_jwt(
    client: TestClient, user: dict, jwt_secret: SecretStr,
    overrides: dict, valid_signature: bool,
) -> None:
    """Профиль недоступен с некорректным JWT."""
    now = int(datetime.now(UTC).timestamp())
    payload = {
        "sub": str(user["id"]),
        "iat": now,
        "exp": now + 60,
        "token_type": "access",
        "session_version": 1,
        **overrides,
    }
    secret = (
        jwt_secret.get_secret_value() if valid_signature else token_urlsafe(32)
    )
    token = jwt.encode(payload, secret, algorithm="HS256")
    response = client.get(
        PROFILE_PATH, headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_profile_rejects_old_session_version(
    client: TestClient, database_path: Path, user: dict, issued_tokens: dict
) -> None:
    """Токен с устаревшей версией сессии не даёт доступа к профилю."""
    token = issued_tokens["access_token"]
    with closing(sqlite3.connect(database_path)) as connection, connection:
        connection.execute(
            "UPDATE users SET session_version = 2 WHERE id = ?", (user["id"],)
        )

    response = client.get(
        PROFILE_PATH, headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 401


def test_openapi_documents_login_and_profile(client: TestClient) -> None:
    """Проверяет описание входа и профиля в OpenAPI."""
    response = client.get("/openapi.json")
    assert response.status_code == 200
    document = response.json()
    login = document["paths"][LOGIN_PATH]["post"]
    profile = document["paths"][PROFILE_PATH]["get"]
    assert set(login["responses"]) == {"200", "401", "422", "503"}
    assert set(profile["responses"]) == {"200", "401"}
    [security] = profile["security"]
    [scheme_name] = security
    scheme = document["components"]["securitySchemes"][scheme_name]
    assert scheme == {
        "type": "http", "scheme": "bearer", "bearerFormat": "JWT",
    }
