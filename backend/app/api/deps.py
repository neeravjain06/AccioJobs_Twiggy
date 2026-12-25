"""Who is calling, and how often. The user only ever comes from a token (PRD 9.2)."""
import time
from collections import Counter
from typing import Annotated

from fastapi import Depends, HTTPException, Request

from app.services import accounts

COOKIE = "twiggy_session"
LOGIN_PER_MINUTE = 20
CHAT_PER_MINUTE = 60
JOIN_PER_MINUTE = 20
BREAK_PER_MINUTE = 20
EVAL_PER_MINUTE = 600  # high enough for a full hidden-test run


async def session_user(request: Request) -> int:
    """Signed in on the website. Needed to change limits or create tokens, so that an
    assistant holding an MCP token can't loosen the diet or allergies it must respect."""
    token = request.cookies.get(COOKIE)
    found = await accounts.find_token(token, "session") if token else None
    if found is None:
        raise HTTPException(401, "Log in on the Twiggy website first.")
    return found.user_id


async def any_user(request: Request) -> int:
    """The website's cookie, or an assistant's bearer token."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if not scheme:
        return await session_user(request)
    found = await accounts.find_token(token.strip(), "mcp") if scheme.lower() == "bearer" else None
    if found is None:
        raise HTTPException(401, "Bad or expired token.", {"WWW-Authenticate": "Bearer"})
    return found.user_id


SessionUser = Annotated[int, Depends(session_user)]
AnyUser = Annotated[int, Depends(any_user)]

# ponytail: counts live in this process's memory. Move them to Postgres if we run several servers.
_window, _hits = 0, Counter()


def reset_limits() -> None:
    _hits.clear()


def rate_limit(name: str, per_minute: int):
    def check(request: Request) -> None:
        global _window
        minute = int(time.monotonic() // 60)
        if minute != _window:
            _window = minute
            _hits.clear()
        key = name, request.client.host if request.client else ""
        _hits[key] += 1
        if _hits[key] > per_minute:
            raise HTTPException(429, "Too many requests. Try again in a minute.", {"Retry-After": "60"})
    return Depends(check)
