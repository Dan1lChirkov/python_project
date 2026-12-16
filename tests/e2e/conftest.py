import asyncio
import socket
import sqlite3
from collections.abc import AsyncIterator
from contextlib import closing
from functools import partial
from http.client import HTTPConnection
from pathlib import Path
from secrets import token_urlsafe
from unittest.mock import AsyncMock

import pytest
import uvicorn
from fastapi import FastAPI

from app.core.security import hash_password


@pytest.fixture
def admin_credentials(database_path: Path) -> dict[str, str]:
    """Создаёт администратора в тестовой базе и возвращает данные входа."""
    credentials = {"login": "shop.admin", "password": token_urlsafe(24)}
    with closing(sqlite3.connect(database_path)) as db, db:
        db.execute(
            "INSERT INTO users "
            "(first_name, last_name, login, password_hash, role) "
            "VALUES ('Анна', 'Иванова', ?, ?, 'admin')",
            (credentials["login"], hash_password(credentials["password"])),
        )
    return credentials


@pytest.fixture
async def http(
    shop_app: FastAPI, redis_command: AsyncMock
) -> AsyncIterator[HTTPConnection]:
    """Запускает Uvicorn и открывает HTTP-соединение на время теста."""
    config = uvicorn.Config(
        shop_app, http="h11", lifespan="on", log_config=None, access_log=False,
        timeout_keep_alive=15, timeout_graceful_shutdown=5,
    )
    server = uvicorn.Server(config)
    # Пара сокетов позволяет проверить HTTP без открытия порта.
    incoming, outgoing = socket.socketpair()
    with incoming, outgoing:
        client = HTTPConnection("localhost")
        task = asyncio.create_task(server.serve(sockets=[]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("Uvicorn failed to start")
                    await asyncio.sleep(0.01)

            shop_app.state.redis.execute_command = redis_command
            protocol = partial(
                config.http_protocol_class,
                config=config,
                server_state=server.server_state,
                app_state=server.lifespan.state,
            )
            loop = asyncio.get_running_loop()
            await loop.connect_accepted_socket(protocol, incoming)
            outgoing.settimeout(10)
            client.sock = outgoing
            client.auto_open = False
            yield client
        finally:
            client.close()
            server.should_exit = True
            await asyncio.wait_for(task, timeout=10)
