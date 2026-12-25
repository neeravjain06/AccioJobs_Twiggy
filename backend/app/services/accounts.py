"""Users, profiles and tokens (PRD 9.1, 14)."""
import asyncio
import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from app.db.models import ApiToken, Profile, User
from app.db.session import Session
from app.services.safety import parse_allergens

LIFETIME = {"session": timedelta(days=7), "mcp": timedelta(days=30), "genie": timedelta(minutes=15)}
_hasher = PasswordHasher()
# Checked when an email is unknown, so that login takes as long as it does for a real user.
_NO_USER_HASH = _hasher.hash(secrets.token_hex())


def _profile_values(diet: str, city: str, address: str, allergens=(), budget: int | None = None,
                    lat: float | None = None, lng: float | None = None,
                    unverified_allergens=()) -> dict:
    known, unverified = parse_allergens([*(allergens or ()), *unverified_allergens])
    return dict(diet=diet, city=city, address=address, budget=budget, lat=lat, lng=lng,
                allergens=sorted(known), unverified_allergens=sorted(unverified))


def _hash(token: str) -> str:
    # The token is 256 random bits, so a fast hash is enough. Passwords need Argon2.
    return hashlib.sha256(token.encode()).hexdigest()


def _issue(s, user_id: int, kind: str) -> tuple[str, ApiToken]:
    token = secrets.token_urlsafe(32)
    row = ApiToken(user_id=user_id, kind=kind, token_hash=_hash(token),
                   expires_at=datetime.now(UTC) + LIFETIME[kind])
    s.add(row)
    return token, row


async def signup(email: str, password: str, **profile) -> str | None:
    """Create an account and return a session token, or None if the email is taken."""
    password_hash = await asyncio.to_thread(_hasher.hash, password)
    async with Session.begin() as s:
        user_id = await s.scalar(insert(User).values(email=email, password_hash=password_hash)
                                 .on_conflict_do_nothing().returning(User.id))
        if user_id is None:
            return None
        s.add(Profile(user_id=user_id, **_profile_values(**profile)))
        return _issue(s, user_id, "session")[0]


async def login(email: str, password: str) -> str | None:
    async with Session.begin() as s:
        user = await s.scalar(select(User).where(User.email == email))
        stored = user.password_hash if user and user.password_hash else _NO_USER_HASH
        try:
            await asyncio.to_thread(_hasher.verify, stored, password)
        except VerifyMismatchError:
            return None
        return _issue(s, user.id, "session")[0]


async def eval_user(diet: str, city: str, allergens=(), budget: int | None = None) -> str:
    """A brand new user with an assistant token, for the automated tests."""
    async with Session.begin() as s:
        user = User(kind="eval")
        s.add(user)
        await s.flush()
        s.add(Profile(user_id=user.id, **_profile_values(
            diet, city, f"{city} city centre", allergens, budget)))
        return _issue(s, user.id, "mcp")[0]


DEMOS = {
    "asha": dict(diet="jain", city="Mumbai", address="14 Linking Road, Bandra, Mumbai"),
    "ravi": dict(diet="nonveg", city="Bengaluru", address="8 Church Street, Bengaluru", allergens=["peanut"]),
    "meera": dict(diet="veg", city="Delhi", address="22 Khan Market, Delhi", allergens=["dairy"], budget=400),
    "sam": dict(diet="eggetarian", city="Pune", address="5 FC Road, Pune"),
}


async def demo_login(name: str) -> str | None:
    """A fresh copy of a demo user every time, so visitors never see each other's orders."""
    if name not in DEMOS:
        return None
    async with Session.begin() as s:
        user = User(kind="demo")
        s.add(user)
        await s.flush()
        s.add(Profile(user_id=user.id, **_profile_values(**DEMOS[name])))
        return _issue(s, user.id, "session")[0]


async def genie_token(user_id: int, chat_session_id: str) -> str:
    """The user's own access, for one chat turn. Genie gets no other way in."""
    async with Session.begin() as s:
        token, row = _issue(s, user_id, "genie")
        row.chat_session_id = chat_session_id
        return token


def _live(*kinds: str):
    return ApiToken.kind.in_(kinds), ApiToken.revoked_at.is_(None), ApiToken.expires_at > datetime.now(UTC)


async def find_token(token: str, *kinds: str) -> ApiToken | None:
    async with Session() as s:
        return await s.scalar(select(ApiToken).where(ApiToken.token_hash == _hash(token), *_live(*kinds)))


async def end_session(token: str) -> None:
    async with Session.begin() as s:
        await s.execute(update(ApiToken).where(ApiToken.token_hash == _hash(token), *_live("session"))
                        .values(revoked_at=datetime.now(UTC)))


async def create_token(user_id: int) -> tuple[str, ApiToken]:
    async with Session.begin() as s:
        token, row = _issue(s, user_id, "mcp")
        await s.flush()
        await s.refresh(row)
        return token, row


async def list_tokens(user_id: int) -> list[ApiToken]:
    async with Session() as s:
        return list(await s.scalars(select(ApiToken).where(ApiToken.user_id == user_id, *_live("mcp"))
                                    .order_by(ApiToken.id)))


async def revoke_token(user_id: int, token_id: int) -> bool:
    async with Session.begin() as s:
        done = await s.scalar(
            update(ApiToken).where(ApiToken.id == token_id, ApiToken.user_id == user_id, *_live("mcp"))
            .values(revoked_at=datetime.now(UTC)).returning(ApiToken.id))
        return done is not None


async def get_profile(user_id: int) -> Profile:
    async with Session() as s:
        return await s.get_one(Profile, user_id)


async def save_profile(user_id: int, **profile) -> Profile:
    async with Session.begin() as s:
        row = await s.get_one(Profile, user_id)
        for field, value in _profile_values(**profile).items():
            setattr(row, field, value)
        return row
