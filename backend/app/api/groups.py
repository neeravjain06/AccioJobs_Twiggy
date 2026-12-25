"""Group orders. The host uses their session; a guest uses a cookie that opens one group only."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, StringConstraints

from app.api.deps import JOIN_PER_MINUTE, SessionUser, rate_limit
from app.api.routes import Allergens, Diet, reply
from app.services import groups
from app.services.results import CartResult, GroupResult, MenuResult, SearchResult

router = APIRouter(prefix="/api")
COOKIE = "twiggy_guest"


@router.post("/group")
async def start(user: SessionUser, response: Response) -> GroupResult:
    return reply(response, await groups.start(user))


@router.get("/group")
async def view(user: SessionUser, response: Response) -> GroupResult:
    return reply(response, await groups.view(user))


@router.delete("/group")
async def end(user: SessionUser, response: Response) -> GroupResult:
    return reply(response, await groups.end(user))


def guest_token(request: Request) -> str:
    if token := request.cookies.get(COOKIE):
        return token
    raise HTTPException(401, "Join a group order first.")


Guest = Annotated[str, Depends(guest_token)]


class Join(BaseModel):
    # Names are shown to other people and to Genie, so keep them short and plain.
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20, pattern=r"^[\w .'-]+$")]
    diet: Diet
    allergens: Allergens = []


@router.get("/join/{code}")
async def is_open(code: str) -> dict:
    return {"open": await groups.is_open(code)}


@router.post("/join/{code}", dependencies=[rate_limit("join", JOIN_PER_MINUTE)])
async def join(code: str, body: Join, response: Response) -> GroupResult:
    token, result = await groups.join(code, body.name, body.diet, body.allergens)
    if token:
        response.set_cookie(COOKIE, token, max_age=int(groups.LINK_LIFETIME.total_seconds()),
                            httponly=True, secure=True, samesite="lax")
    return reply(response, result)


@router.get("/guest")
async def guest_view(token: Guest, response: Response) -> GroupResult:
    return reply(response, await groups.guest_view(token))


@router.get("/guest/restaurants")
async def guest_restaurants(token: Guest, response: Response, query: str = "") -> SearchResult:
    return reply(response, await groups.guest_restaurants(token, query))


@router.get("/guest/restaurants/{restaurant_id}/menu")
async def guest_menu(token: Guest, response: Response, restaurant_id: str) -> MenuResult:
    return reply(response, await groups.guest_menu(token, restaurant_id))


class GuestDish(BaseModel):
    dish_id: str
    quantity: int = 1
    mode: str = "add"


@router.post("/guest/items")
async def guest_add(token: Guest, response: Response, body: GuestDish) -> CartResult:
    return reply(response, await groups.guest_add(token, body.dish_id, body.quantity, body.mode))
