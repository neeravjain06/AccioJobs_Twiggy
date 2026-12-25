"""Load restaurants and dishes. Safe to run repeatedly.

From backend/:  python -m scripts.seed
"""
import asyncio
import json
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import Dish, Restaurant
from app.db.session import Session, engine

DATA = Path(__file__).resolve().parents[2] / "data"


async def seed() -> tuple[int, int]:
    counts = []
    async with Session.begin() as s:
        for model, filename in ((Restaurant, "restaurants.json"), (Dish, "dishes.json")):
            rows = json.loads((DATA / filename).read_text(encoding="utf-8"))
            for i in range(0, len(rows), 1000):  # Postgres allows 32,767 parameters per query
                await s.execute(insert(model).values(rows[i:i + 1000]).on_conflict_do_nothing())
            counts.append(await s.scalar(select(func.count()).select_from(model)))
    return counts[0], counts[1]


async def main() -> None:
    restaurants, dishes = await seed()
    print(f"{restaurants} restaurants, {dishes} dishes")
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
