import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from fastapi.testclient import TestClient

REGISTER_PATH = "/api/v1/auth/register"


@pytest.fixture
def registration() -> dict[str, str]:
    """Готовит данные для регистрации покупателя."""
    return {
        "first_name": "  Имя ",
        "last_name": "Фамилия",
        "login": "  New.Buyer ",
        "password": " Sample-password-42 ",
    }


def test_register_user(
    client: TestClient, database_path: Path, registration: dict[str, str]
) -> None:
    """Регистрация создаёт покупателя и сохраняет хеш пароля."""
    response = client.post(REGISTER_PATH, json=registration)

    assert response.status_code == 201
    assert response.json() == {
        "id": 1,
        "first_name": "Имя",
        "last_name": "Фамилия",
        "login": "new.buyer",
        "role": "user",
    }
    with closing(sqlite3.connect(database_path)) as connection:
        (login, role, password_hash) = connection.execute(
            "SELECT login, role, password_hash FROM users"
        ).fetchone()
    assert (login, role) == ("new.buyer", "user")
    assert password_hash.startswith("$argon2id$")
    Argon2id.verify_phc_encoded(
        registration["password"].encode("utf-8"), password_hash
    )


@pytest.mark.parametrize(
    ("name_length", "login_length", "password_length"),
    [(1, 3, 8), (100, 64, 128)],
)
def test_registration_and_login_accept_field_boundaries(
    client: TestClient,
    name_length: int,
    login_length: int,
    password_length: int,
) -> None:
    """Регистрация и вход допускают граничную длину полей."""
    credentials = {
        "login": "a" * login_length,
        "password": "я" * password_length,
    }
    registration = client.post(
        REGISTER_PATH,
        json={
            "first_name": "А" * name_length,
            "last_name": "Б" * name_length,
            **credentials,
        },
    )
    assert registration.status_code == 201
    login = client.post("/api/v1/auth/login", json=credentials)
    assert login.status_code == 200


def test_duplicate_login_uses_normalized_value(
    client: TestClient, registration: dict[str, str]
) -> None:
    """Регистр и пробелы по краям не делают логин уникальным."""
    assert client.post(REGISTER_PATH, json=registration).status_code == 201

    response = client.post(
        REGISTER_PATH, json={**registration, "login": "NEW.BUYER"}
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "Login already exists"}


def test_parallel_registrations_save_only_one_user(
    client: TestClient, database_path: Path, registration: dict[str, str]
) -> None:
    """Одновременные регистрации с одним логином создают один аккаунт."""
    with ThreadPoolExecutor(2) as executor:
        attempts = [
            executor.submit(client.post, REGISTER_PATH, json=registration)
            for _ in range(2)
        ]
        statuses = sorted(
            attempt.result(timeout=10).status_code for attempt in attempts
        )

    assert statuses == [201, 409]
    with closing(sqlite3.connect(database_path)) as connection:
        rows = connection.execute("SELECT count(*) FROM users").fetchone()
        assert rows == (1,)


@pytest.mark.parametrize(
    ("field", "invalid_value"),
    [
        ("first_name", "  "),
        ("last_name", "a" * 101),
        ("login", "ab"),
        ("login", "a" * 65),
        ("login", "bad login"),
        ("password", "x" * 7),
        ("password", "x" * 129),
        ("role", "admin"),
    ],
)
def test_invalid_registration_does_not_save_or_echo_password(
    client: TestClient,
    database_path: Path,
    registration: dict[str, str],
    field: str,
    invalid_value: str,
) -> None:
    """Ошибка регистрации не создаёт аккаунт и не раскрывает пароль."""
    payload = {**registration, field: invalid_value}
    response = client.post(REGISTER_PATH, json=payload)

    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["loc"] == ["body", field]
    assert set(error) == {"loc", "msg", "type"}
    assert payload["password"] not in response.text
    with closing(sqlite3.connect(database_path)) as connection:
        rows = connection.execute("SELECT count(*) FROM users").fetchone()
        assert rows == (0,)


@pytest.mark.parametrize(
    "field", ["first_name", "last_name", "login", "password"]
)
def test_required_registration_field(
    client: TestClient, registration: dict[str, str], field: str
) -> None:
    """API указывает, какое поле регистрации пропущено."""
    payload = registration.copy()
    del payload[field]
    response = client.post(REGISTER_PATH, json=payload)

    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["loc"] == ["body", field]
    assert set(error) == {"loc", "msg", "type"}
    assert registration["password"] not in response.text


def test_openapi_documents_registration(client: TestClient) -> None:
    """Проверяет описание регистрации в OpenAPI."""
    response = client.get("/openapi.json")

    assert response.status_code == 200
    document = response.json()
    operation = document["paths"][REGISTER_PATH]["post"]
    assert set(operation["responses"]) == {"201", "409", "422"}
    schemas = document["components"]["schemas"]
    assert schemas["UserRegistration"]["properties"]["password"]["writeOnly"]
    assert set(schemas["UserResponse"]["properties"]) == {
        "id", "first_name", "last_name", "login", "role",
    }
