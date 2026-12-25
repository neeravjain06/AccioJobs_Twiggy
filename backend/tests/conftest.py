import asyncio
import os
import socket
import threading
import time
from pathlib import Path

import pytest

from app import config

url = os.environ.get("TEST_DATABASE_URL", "")
if "test" not in url.rsplit("/", 1)[-1]:
    pytest.exit("Set TEST_DATABASE_URL to a database whose name contains 'test'. Tests wipe user data.", 2)
config.DATABASE_URL = url

from alembic import command
from alembic.config import Config
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import session
from app.db.models import Dish, Profile, Restaurant, User

# Each test has its own event loop, and a pooled connection can't move between loops.
session.engine = create_async_engine(url, poolclass=NullPool)
session.Session.configure(bind=session.engine)

from evals.common import DISHES, RESTAURANTS, find, named  # noqa: F401 (used by the tests)
from scripts.seed import seed


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="session", autouse=True)
def database():
    command.upgrade(Config(str(Path(__file__).parents[1] / "alembic.ini")), "head")
    asyncio.run(seed())


@pytest.fixture(scope="session")
def server(database):
    """The real app on a real port, for tests that need MCP over HTTP."""
    import uvicorn

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config.MCP_URL = f"http://127.0.0.1:{port}/mcp"
    from app.main import app
    running = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning"))
    thread = threading.Thread(target=running.run, daemon=True)
    thread.start()
    while not running.started:
        assert thread.is_alive(), "the server did not start"
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    running.should_exit = True
    thread.join()


@pytest.fixture(autouse=True)
async def clean(database, anyio_backend):
    async with session.Session.begin() as s:
        await s.execute(text("TRUNCATE users CASCADE"))


async def make_user(diet="nonveg", allergens=(), city="Bengaluru", budget=None, unverified=()):
    async with session.Session.begin() as s:
        user = User(kind="eval")
        s.add(user)
        await s.flush()
        s.add(Profile(user_id=user.id, city=city, diet=diet, allergens=list(allergens),
                      unverified_allergens=list(unverified), budget=budget, address="12 Test Street"))
        return user.id


async def set_profile(user_id, **values):
    async with session.Session.begin() as s:
        await s.execute(update(Profile).where(Profile.user_id == user_id).values(**values))


async def set_dish(dish_id, **values):
    async with session.Session.begin() as s:
        await s.execute(update(Dish).where(Dish.id == dish_id).values(**values))


async def set_open(restaurant_id, is_open):
    async with session.Session.begin() as s:
        await s.execute(update(Restaurant).where(Restaurant.id == restaurant_id).values(is_open=is_open))


async def age_preview(confirmation_id, minutes):
    async with session.Session.begin() as s:
        await s.execute(text("UPDATE previews SET expires_at = expires_at - make_interval(mins => :m) "
                             "WHERE id = :id"), {"m": minutes, "id": confirmation_id})


async def count(table):
    async with session.Session() as s:
        return await s.scalar(text(f"SELECT count(*) FROM {table}"))




async def shift_order(order_id, seconds):
    """Pretend the order was placed this much earlier."""
    async with session.Session.begin() as s:
        await s.execute(text("UPDATE orders SET placed_at = placed_at - make_interval(secs => :n) "
                             "WHERE id = :id"), {"n": seconds, "id": order_id})
