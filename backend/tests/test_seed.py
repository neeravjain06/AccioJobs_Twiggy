import pytest
from sqlalchemy import text

from app.db import session
from scripts.seed import seed

pytestmark = pytest.mark.anyio


async def fingerprint():
    async with session.Session() as s:
        return [await s.scalar(text(f"SELECT md5(string_agg(t::text, '|' ORDER BY id)) FROM {t} t"))
                for t in ("restaurants", "dishes")]


async def test_seed_counts_and_second_run_changes_nothing():
    before = await fingerprint()
    assert await seed() == (120, 3000)
    assert await fingerprint() == before
