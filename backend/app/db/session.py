from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import config

if not config.DATABASE_URL:
    raise RuntimeError("DATABASE_URL is not set. Copy backend/.env.example to backend/.env.")

engine = create_async_engine(config.DATABASE_URL, pool_pre_ping=True)  # hosted databases drop idle connections

# Every service call opens its own transaction: `async with Session.begin() as s:`
Session = async_sessionmaker(engine, expire_on_commit=False)
