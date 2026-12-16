import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

PROMOTIONS = "/api/v1/promotions"
ALL_PROMOTIONS = f"{PROMOTIONS}?include_inactive=true"
PROMO = {
    "title": "Неделя книг",
    "description": "Бесплатная доставка",
    "starts_at": "2027-01-11T00:00:00+03:00",
    "ends_at": "2027-01-18T00:00:00+03:00",
}


@pytest.fixture
def promotion(client: TestClient, admin_headers: dict[str, str]) -> dict:
    """Создаёт акцию через API администратора."""
    response = client.post(PROMOTIONS, headers=admin_headers, json=PROMO)
    assert response.status_code == 201
    return response.json()


def test_admin_manages_promotion(
    client: TestClient, admin_headers: dict[str, str], database_path: Path
) -> None:
    """Администратор может создать, изменить и удалить акцию."""
    payload = {**PROMO, "title": "  Неделя книг  "}
    created = client.post(PROMOTIONS, headers=admin_headers, json=payload)
    assert created.status_code == 201
    assert created.json() == {
        "id": 1,
        "title": "Неделя книг",
        "description": "Бесплатная доставка",
        "starts_at": "2027-01-10T21:00:00Z",
        "ends_at": "2027-01-17T21:00:00Z",
    }
    path = f"{PROMOTIONS}/1"
    changes = {"title": "А" * 255, "ends_at": "2027-01-23T12:00:00Z"}
    updated = client.patch(path, headers=admin_headers, json=changes)
    assert updated.status_code == 200
    assert updated.json() == {**created.json(), **changes}
    listing = client.get(ALL_PROMOTIONS, headers=admin_headers)
    assert listing.json() == [updated.json()]
    with closing(sqlite3.connect(database_path)) as db:
        row = db.execute("SELECT title, ends_at FROM promotions").fetchone()
        assert row == (changes["title"], "2027-01-23 12:00:00.000000")

    deleted = client.delete(path, headers=admin_headers)
    assert deleted.status_code == 204 and deleted.content == b""
    assert client.get(ALL_PROMOTIONS, headers=admin_headers).json() == []
    assert client.delete(path, headers=admin_headers).status_code == 404


def test_promotion_accepts_offset_minutes_at_the_upper_bound(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """При переводе в UTC учитывается смещение на 59 минут."""
    payload = {
        **PROMO,
        "starts_at": "2027-01-11T00:00:00+00:59",
        "ends_at": "2027-01-10T23:01:00.000001Z",
    }
    response = client.post(PROMOTIONS, headers=admin_headers, json=payload)

    assert response.status_code == 201
    assert response.json()["starts_at"] == "2027-01-10T23:01:00Z"
    assert response.json()["ends_at"] == payload["ends_at"]


def test_public_display_window_and_admin_listing(
    client: TestClient, admin_headers: dict[str, str], promotion: dict
) -> None:
    """Акция видна с момента начала и до момента окончания показа."""
    start = datetime.fromisoformat(promotion["starts_at"])
    end = datetime.fromisoformat(promotion["ends_at"])
    tick = timedelta(microseconds=1)
    with patch("app.services.promotions.datetime") as clock:
        for now, expected in (
            (start - tick, []),
            (start, [promotion]),
            (end - tick, [promotion]),
            (end, []),
            (end + tick, []),
        ):
            clock.now.return_value = now
            public = client.get(PROMOTIONS)
            assert public.status_code == 200 and public.json() == expected
            filtered = client.get(PROMOTIONS, headers=admin_headers)
            assert filtered.status_code == 200 and filtered.json() == expected
            full = client.get(ALL_PROMOTIONS, headers=admin_headers)
            assert full.status_code == 200 and full.json() == [promotion]


def test_promotions_filter_before_pagination(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    """Сначала отбираются подходящие акции, затем нужная страница."""
    for day in (1, 2, 2, 8):
        body = {
            **PROMO,
            "starts_at": f"2027-01-{day:02d}T12:00:00Z",
        }
        response = client.post(PROMOTIONS, headers=admin_headers, json=body)
        assert response.status_code == 201
    with patch("app.services.promotions.datetime") as clock:
        clock.now.return_value = datetime(2027, 1, 3, tzinfo=UTC)
        first = client.get(PROMOTIONS, params={"limit": 2})
        assert [row["id"] for row in first.json()] == [3, 2]
        second = client.get(PROMOTIONS, params={"limit": 2, "offset": 2})
        assert [row["id"] for row in second.json()] == [1]
        last = client.get(PROMOTIONS, params={"offset": 3})
        assert last.status_code == 200 and last.json() == []
        full = client.get(
            PROMOTIONS,
            params={"include_inactive": True, "limit": 2, "offset": 1},
            headers=admin_headers,
        )
        assert [row["id"] for row in full.json()] == [3, 2]


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("GET", ALL_PROMOTIONS, None),
        ("POST", PROMOTIONS, PROMO),
        ("PATCH", f"{PROMOTIONS}/1", {"description": "Другой текст"}),
        ("DELETE", f"{PROMOTIONS}/1", None),
    ],
)
def test_management_requires_administrator(
    client: TestClient,
    headers: dict[str, str],
    database_path: Path,
    method: str,
    path: str,
    payload: dict | None,
) -> None:
    """Управление акциями доступно только администратору."""
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute(
            "INSERT INTO promotions (title, description, starts_at, ends_at) "
            "VALUES ('Будущая акция', 'Текст', '2099-01-01', '2099-01-10')"
        )
    arguments = {"json": payload} if payload else {}
    guest = client.request(method, path, **arguments)
    assert guest.status_code == 401
    assert guest.headers["WWW-Authenticate"] == "Bearer"
    denied = client.request(method, path, headers=headers, **arguments)
    assert denied.status_code == 403
    with patch("app.services.promotions.datetime") as clock:
        clock.now.return_value = datetime(2027, 1, 1, tzinfo=UTC)
        assert client.get(PROMOTIONS, headers=headers).json() == []
    with closing(sqlite3.connect(database_path)) as db:
        rows = db.execute(
            "SELECT title, description FROM promotions"
        ).fetchall()
    assert rows == [("Будущая акция", "Текст")]


def test_full_list_rejects_an_invalid_token(client: TestClient) -> None:
    """Недействительный токен не открывает полный список акций."""
    response = client.get(
        ALL_PROMOTIONS, headers={"Authorization": "Bearer invalid"}
    )
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"offset": 2**63},
        {"include_inactive": "all"},
        {"active": "true"},
    ],
)
def test_invalid_promotion_filters(client: TestClient, params: dict) -> None:
    """API указывает на неверный параметр списка акций."""
    response = client.get(PROMOTIONS, params=params)
    assert response.status_code == 422
    [parameter] = params
    assert response.json()["detail"][0]["loc"] == ["query", parameter]


@pytest.mark.parametrize(
    "changes",
    [
        {"title": "  "},
        {"title": "А" * 256},
        {"description": " \t "},
        {"description": None},
        {"title": "Заголовок\x00"},
        {"id": 2},
        {"starts_at": None},
        {"starts_at": "2027-01-01T10:00:00"},
        {"ends_at": "tomorrow"},
        {"starts_at": 123456},
        {"starts_at": "0001-01-01T00:00:00+03:00"},
        {"ends_at": "9999-12-31T23:59:59-01:00"},
        {"starts_at": "2027-01-11T00:00:00+03:60"},
        {"ends_at": "2027-01-18T00:00:00-0160"},
        {"ends_at": "2027-01-18T00:00:00+00:00:60"},
        {"starts_at": "2027-01-17T21:00:00Z"},
        {"ends_at": "2027-01-10T20:59:59Z"},
        {
            "title": "Изменение обеих дат",
            "starts_at": "2027-01-01T10:00:00Z",
            "ends_at": "2027-01-01T12:00:00+03:00",
        },
    ],
)
def test_invalid_promotion_writes_preserve_existing_data(
    client: TestClient,
    admin_headers: dict[str, str],
    promotion: dict,
    changes: dict,
) -> None:
    """При ошибке записи данные акции остаются прежними."""
    create = client.post(
        PROMOTIONS, headers=admin_headers, json={**PROMO, **changes}
    )
    update = client.patch(
        f"{PROMOTIONS}/{promotion['id']}", headers=admin_headers, json=changes
    )
    assert create.status_code == update.status_code == 422
    listing = client.get(ALL_PROMOTIONS, headers=admin_headers)
    assert listing.json() == [promotion]


def test_creation_requires_all_fields_and_patch_requires_changes(
    client: TestClient, admin_headers: dict[str, str], promotion: dict
) -> None:
    """Для создания нужны все поля, для изменения — хотя бы одно."""
    create = client.post(PROMOTIONS, headers=admin_headers, json={})
    assert create.status_code == 422
    missing = {error["loc"][-1] for error in create.json()["detail"]}
    assert missing == set(PROMO)
    update = client.patch(
        f"{PROMOTIONS}/{promotion['id']}", headers=admin_headers, json={}
    )
    assert update.status_code == 422


@pytest.mark.parametrize(
    ("promotion_id", "expected"),
    [(999, 404), (0, 422), (2**63, 422), ("abc", 422)],
)
def test_unknown_or_invalid_promotion_id(
    client: TestClient,
    admin_headers: dict[str, str],
    promotion_id: int | str,
    expected: int,
) -> None:
    """API различает неверный ID и отсутствие акции."""
    path = f"{PROMOTIONS}/{promotion_id}"
    update = client.patch(path, headers=admin_headers, json={"title": "Акция"})
    delete = client.delete(path, headers=admin_headers)
    assert update.status_code == delete.status_code == expected


def test_concurrent_date_changes_cannot_invert_period(
    client: TestClient, admin_headers: dict[str, str], promotion: dict
) -> None:
    """Одновременные правки дат сохраняют корректный период акции."""
    path = f"{PROMOTIONS}/{promotion['id']}"
    changes = [
        {"starts_at": "2027-01-16T00:00:00Z"},
        {"ends_at": "2027-01-12T00:00:00Z"},
    ]
    with ThreadPoolExecutor(2) as pool:
        requests = [
            pool.submit(client.patch, path, headers=admin_headers, json=data)
            for data in changes
        ]
        responses = [request.result(timeout=10) for request in requests]
    assert sorted(response.status_code for response in responses) == [200, 422]
    [saved] = [r.json() for r in responses if r.status_code == 200]
    assert client.get(ALL_PROMOTIONS, headers=admin_headers).json() == [saved]


def test_promotions_openapi(client: TestClient) -> None:
    """Проверяет описание операций с акциями в OpenAPI."""
    paths = client.get("/openapi.json").json()["paths"]
    listing = paths[PROMOTIONS]["get"]
    assert {} in listing["security"]
    assert {"HTTPBearer": []} in listing["security"]
    assert set(listing["responses"]) == {"200", "401", "403", "422"}
    assert {param["name"] for param in listing["parameters"]} == {
        "limit", "offset", "include_inactive",
    }
    create = paths[PROMOTIONS]["post"]
    update = paths[PROMOTIONS + "/{id}"]["patch"]
    delete = paths[PROMOTIONS + "/{id}"]["delete"]
    for operation in (create, update, delete):
        assert operation["security"] == [{"HTTPBearer": []}]
    assert set(create["responses"]) == {"201", "401", "403", "422"}
    assert set(update["responses"]) == {"200", "401", "403", "404", "422"}
    assert set(delete["responses"]) == {"204", "401", "403", "404", "422"}
    assert "content" not in delete["responses"]["204"]
