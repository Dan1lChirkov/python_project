import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User


@pytest.mark.anyio
async def test_database_rejects_unknown_role(
    session: AsyncSession, user: dict
) -> None:
    """База отклоняет неизвестную роль и сохраняет прежнюю."""
    account = await session.get(User, user["id"])
    assert account is not None
    account.role = "guest"
    with pytest.raises(IntegrityError, match="ck_users_role"):
        await session.flush()
    await session.rollback()
    await session.refresh(account)
    assert account.role == "user"


def test_admin_dependency_requires_authentication_and_role(
    client: TestClient,
    database_path: Path,
    issued_tokens: dict,
    account_credentials: dict[str, str],
) -> None:
    """Права администратора проверяются при каждом запросе."""
    path = "/api/v1/categories"
    payload = {"name": "Книги"}
    unauthenticated = client.post(path, json=payload)
    assert unauthenticated.status_code == 401
    assert unauthenticated.headers["WWW-Authenticate"] == "Bearer"

    headers = {"Authorization": f"Bearer {issued_tokens['access_token']}"}
    denied = client.post(path, headers=headers, json=payload)
    assert denied.status_code == 403
    assert denied.json() == {"detail": "Administrator role required"}

    set_role = "UPDATE users SET role = ? WHERE login = ?"
    login = account_credentials["login"]
    with closing(sqlite3.connect(database_path)) as connection:
        with connection:
            connection.execute(set_role, ("admin", login))
        created = client.post(path, headers=headers, json=payload)
        assert created.status_code == 201

        with connection:
            connection.execute(set_role, ("user", login))
    item_path = f"{path}/{created.json()['id']}"
    rename = {"name": "Учебники"}
    anonymous = client.patch(item_path, json=rename)
    assert anonymous.status_code == 401
    assert anonymous.headers["WWW-Authenticate"] == "Bearer"
    denied = client.patch(item_path, headers=headers, json=rename)
    assert denied.status_code == 403
    assert client.get(path).json() == [created.json()]
