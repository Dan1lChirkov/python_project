import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from fastapi.testclient import TestClient

from app.services import auth

PASSWORD_PATH = "/api/v1/me/password"
NEW_PASSWORD = "  New-password-42  "


@pytest.fixture
def password_change(account_credentials: dict[str, str]) -> dict[str, str]:
    """Готовит текущий и новый пароли для запроса."""
    return {
        "current_password": account_credentials["password"],
        "new_password": NEW_PASSWORD,
    }


def _password_state(database_path: Path) -> tuple[str, int]:
    """Читает хеш пароля и версию сессии из базы."""
    with closing(sqlite3.connect(database_path)) as connection:
        state = connection.execute(
            "SELECT password_hash, session_version FROM users"
        ).fetchone()
    assert state is not None
    return state


def test_change_password_after_refresh_revokes_all_existing_tokens(
    client: TestClient,
    database_path: Path,
    issued_tokens: dict[str, Any],
    account_credentials: dict[str, str],
    password_change: dict[str, str],
) -> None:
    """Смена пароля отзывает все токены, включая обновлённые."""
    another_login = client.post("/api/v1/auth/login", json=account_credentials)
    assert another_login.status_code == 200
    refreshed = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": issued_tokens["refresh_token"]},
    )
    assert refreshed.status_code == 200
    rotated_tokens = refreshed.json()
    headers = {"Authorization": f"Bearer {rotated_tokens['access_token']}"}
    assert client.get("/api/v1/me", headers=headers).status_code == 200
    previous_hash, previous_version = _password_state(database_path)

    response = client.patch(
        PASSWORD_PATH, headers=headers, json=password_change
    )

    assert response.status_code == 204 and response.content == b""
    password_hash, session_version = _password_state(database_path)
    assert session_version == previous_version + 1
    assert password_hash != previous_hash
    Argon2id.verify_phc_encoded(NEW_PASSWORD.encode(), password_hash)

    for pair in (issued_tokens, rotated_tokens, another_login.json()):
        profile = client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {pair['access_token']}"},
        )
        assert profile.status_code == 401
        refresh = client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": pair["refresh_token"]},
        )
        assert refresh.status_code == 401

    old_login = client.post("/api/v1/auth/login", json=account_credentials)
    assert old_login.status_code == 401
    new_login = client.post(
        "/api/v1/auth/login",
        json={**account_credentials, "password": NEW_PASSWORD},
    )
    assert new_login.status_code == 200
    token = new_login.json()["access_token"]
    profile = client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert profile.status_code == 200
    refreshed = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": new_login.json()["refresh_token"]},
    )
    assert refreshed.status_code == 200


def test_password_change_only_revokes_the_current_users_sessions(
    client: TestClient,
    headers: dict[str, str],
    password_change: dict[str, str],
) -> None:
    """Смена пароля не влияет на сессии другого пользователя."""
    credentials = {"login": "other.buyer", "password": "Other-password-42"}
    other = client.post(
        "/api/v1/auth/register",
        json={"first_name": "Иван", "last_name": "Иванов", **credentials},
    )
    assert other.status_code == 201
    login = client.post("/api/v1/auth/login", json=credentials)
    assert login.status_code == 200
    tokens = login.json()

    changed = client.patch(
        PASSWORD_PATH, headers=headers, json=password_change
    )
    assert changed.status_code == 204
    profile = client.get(
        "/api/v1/me",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert profile.status_code == 200 and profile.json() == other.json()
    refreshed = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert refreshed.status_code == 200
    new_token = refreshed.json()["access_token"]
    profile = client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {new_token}"}
    )
    assert profile.status_code == 200 and profile.json() == other.json()
    login_again = client.post("/api/v1/auth/login", json=credentials)
    assert login_again.status_code == 200


def test_wrong_current_password_leaves_existing_session_valid(
    client: TestClient,
    database_path: Path,
    headers: dict[str, str],
    password_change: dict[str, str],
) -> None:
    """Неверный текущий пароль не завершает сессию."""
    previous_state = _password_state(database_path)
    response = client.patch(
        PASSWORD_PATH,
        headers=headers,
        json={**password_change, "current_password": "incorrect-password"},
    )

    assert response.status_code == 400
    assert response.json() == {"detail": "Incorrect current password"}
    assert _password_state(database_path) == previous_state
    assert client.get("/api/v1/me", headers=headers).status_code == 200


def test_password_change_requires_access_token(
    client: TestClient, password_change: dict[str, str]
) -> None:
    """Сменить пароль можно только после входа."""
    response = client.patch(PASSWORD_PATH, json=password_change)

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_password_change_requires_both_passwords(
    client: TestClient, headers: dict[str, str]
) -> None:
    """Для смены пароля нужны текущий и новый пароли."""
    response = client.patch(PASSWORD_PATH, headers=headers, json={})
    assert response.status_code == 422
    missing = {error["loc"][-1] for error in response.json()["detail"]}
    assert missing == {"current_password", "new_password"}


@pytest.mark.parametrize("length", [8, 128])
def test_password_change_accepts_boundary_lengths(
    client: TestClient,
    headers: dict[str, str],
    account_credentials: dict[str, str],
    length: int,
) -> None:
    """Новый пароль может иметь минимальную или максимальную длину."""
    password = "я" * length
    response = client.patch(
        PASSWORD_PATH,
        headers=headers,
        json={
            "current_password": account_credentials["password"],
            "new_password": password,
        },
    )
    assert response.status_code == 204
    login = client.post(
        "/api/v1/auth/login",
        json={"login": account_credentials["login"], "password": password},
    )
    assert login.status_code == 200


@pytest.mark.parametrize(
    ("field", "invalid_value"),
    [
        ("current_password", ""),
        ("current_password", "x" * 129),
        ("new_password", "x" * 7),
        ("new_password", "x" * 129),
        ("role", "admin"),
    ],
)
def test_invalid_password_change_excludes_input_values(
    client: TestClient,
    database_path: Path,
    headers: dict[str, str],
    password_change: dict[str, str],
    field: str,
    invalid_value: str,
) -> None:
    """При ошибке смены пароля введённые значения не попадают в ответ."""
    previous_state = _password_state(database_path)
    payload = {**password_change, field: invalid_value}
    response = client.patch(PASSWORD_PATH, headers=headers, json=payload)

    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["loc"] == ["body", field]
    assert set(error) == {"loc", "msg", "type"}
    assert password_change["current_password"] not in response.text
    assert NEW_PASSWORD.strip() not in response.text
    assert _password_state(database_path) == previous_state


def test_parallel_password_changes_update_once(
    client: TestClient,
    database_path: Path,
    headers: dict[str, str],
    password_change: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """При одновременной смене пароля проходит только один запрос."""
    previous_hash, previous_version = _password_state(database_path)
    verify_password = auth.verify_password
    barrier = Barrier(2, timeout=5)

    def verify_before_update(password: str, password_hash: str) -> bool:
        """Ждёт, пока оба потока проверят текущий пароль."""
        valid = verify_password(password, password_hash)
        barrier.wait()
        return valid

    monkeypatch.setattr(auth, "verify_password", verify_before_update)
    with ThreadPoolExecutor(2) as executor:
        attempts = {
            password: executor.submit(
                client.patch,
                PASSWORD_PATH,
                headers=headers,
                json={**password_change, "new_password": password},
            )
            for password in (NEW_PASSWORD, "Other-new-password-42")
        }
        results = {
            password: attempt.result(timeout=10).status_code
            for password, attempt in attempts.items()
        }

    assert sorted(results.values()) == [204, 409]
    [winning_password] = [key for key, code in results.items() if code == 204]
    password_hash, session_version = _password_state(database_path)
    assert session_version == previous_version + 1
    assert password_hash != previous_hash
    Argon2id.verify_phc_encoded(winning_password.encode(), password_hash)


def test_openapi_documents_password_change(client: TestClient) -> None:
    """Проверяет описание смены пароля в OpenAPI."""
    response = client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    operation = spec["paths"][PASSWORD_PATH]["patch"]
    assert set(operation["responses"]) == {"204", "400", "401", "409", "422"}
    assert "content" not in operation["responses"]["204"]
    assert operation["security"]
    schema = spec["components"]["schemas"]["ChangePasswordRequest"]
    assert set(schema["required"]) == {"current_password", "new_password"}
    assert all(field["writeOnly"] for field in schema["properties"].values())
