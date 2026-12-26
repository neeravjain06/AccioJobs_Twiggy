"""REST routes: read the request, call a service, return its result. No rules live here."""
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.api.deps import COOKIE, EVAL_PER_MINUTE, LOGIN_PER_MINUTE, AnyUser, SessionUser, rate_limit
from app.services import accounts, audit, cart, orders, search
from app.services.geo import CITY_CENTRES, find_city
from app.services.results import (
    ActivityList, CartResult, MenuResult, OrderDetail, OrderList, OrderResult, PreviewResult, SearchResult)

router = APIRouter(prefix="/api")
HTTP_STATUS = {"OK": 200, "NOT_FOUND": 404, "INVALID_INPUT": 422}


def reply(response: Response, result):
    response.status_code = HTTP_STATUS.get(result.code, 409)
    return result


def _city(name: str) -> str:
    if city := find_city(name):
        return city
    raise ValueError(f"city must be one of {', '.join(CITY_CENTRES)}")


City = Annotated[str, AfterValidator(_city)]
Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
Allergens = Annotated[list[Annotated[str, StringConstraints(max_length=100)]], Field(max_length=30)]
Budget = Annotated[int, Field(ge=0, le=1_000_000)]
Email = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=254,
                                         pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]


# --- accounts ---

class ProfileIn(BaseModel):
    address: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    city: City
    diet: Diet
    allergens: Allergens = []
    budget: Budget | None = None
    lat: Annotated[float, Field(ge=-90, le=90)] | None = None
    lng: Annotated[float, Field(ge=-180, le=180)] | None = None

    @model_validator(mode="after")
    def both_or_neither(self):
        if (self.lat is None) != (self.lng is None):
            raise ValueError("send both lat and lng, or neither")
        return self


class ProfileUpdate(ProfileIn):
    # Both required: a client that forgets one gets an error instead of erasing allergies.
    allergens: Allergens
    unverified_allergens: Allergens


class ProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    address: str
    city: str
    diet: str
    allergens: list[str]
    unverified_allergens: list[str]
    budget: int | None
    lat: float | None
    lng: float | None


class Login(BaseModel):
    email: Email
    password: Annotated[str, Field(max_length=200)]


class Signup(ProfileIn):
    email: Email
    password: Annotated[str, Field(min_length=8, max_length=200)]


class Done(BaseModel):
    ok: bool = True


def _start_session(response: Response, token: str) -> Done:
    response.set_cookie(COOKIE, token, max_age=int(accounts.LIFETIME["session"].total_seconds()),
                        httponly=True, secure=True, samesite="lax")
    return Done()


@router.post("/auth/signup", status_code=201, dependencies=[rate_limit("signup", LOGIN_PER_MINUTE)])
async def signup(body: Signup, response: Response) -> Done:
    token = await accounts.signup(**body.model_dump())
    if token is None:
        raise HTTPException(409, "That email already has an account. Log in instead.")
    return _start_session(response, token)


@router.post("/auth/login", dependencies=[rate_limit("login", LOGIN_PER_MINUTE)])
async def login(body: Login, response: Response) -> Done:
    token = await accounts.login(body.email, body.password)
    if token is None:
        raise HTTPException(401, "Wrong email or password.")
    return _start_session(response, token)


@router.post("/auth/demo/{name}", dependencies=[rate_limit("demo", LOGIN_PER_MINUTE)])
async def demo(name: str, response: Response) -> Done:
    token = await accounts.demo_login(name)
    if token is None:
        raise HTTPException(404, "No such demo user.")
    return _start_session(response, token)


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, response: Response) -> None:
    if token := request.cookies.get(COOKIE):
        await accounts.end_session(token)
    response.delete_cookie(COOKIE, httponly=True, secure=True, samesite="lax")


@router.get("/profile")
async def read_profile(user: AnyUser) -> ProfileOut:
    return ProfileOut.model_validate(await accounts.get_profile(user))


@router.put("/profile")
async def write_profile(user: SessionUser, body: ProfileUpdate) -> ProfileOut:
    return ProfileOut.model_validate(await accounts.save_profile(user, **body.model_dump()))


class TokenOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: datetime
    expires_at: datetime


class NewToken(TokenOut):
    token: str  # shown once; only its hash is stored


@router.get("/tokens")
async def read_tokens(user: SessionUser) -> list[TokenOut]:
    return [TokenOut.model_validate(t) for t in await accounts.list_tokens(user)]


@router.post("/tokens", status_code=201)
async def create_token(user: SessionUser) -> NewToken:
    token, row = await accounts.create_token(user)
    return NewToken(token=token, **TokenOut.model_validate(row).model_dump())


@router.delete("/tokens/{token_id}", status_code=204)
async def revoke_token(user: SessionUser, token_id: int) -> None:
    if not await accounts.revoke_token(user, token_id):
        raise HTTPException(404, "No such token.")


class EvalProfile(BaseModel):
    diet: Diet
    city: City
    allergens: Allergens | None = None
    budget: Budget | None = None


class EvalToken(BaseModel):
    token: str


@router.post("/eval/token", dependencies=[rate_limit("eval", EVAL_PER_MINUTE)])
async def eval_token(body: EvalProfile) -> EvalToken:
    return EvalToken(token=await accounts.eval_user(**body.model_dump()))


# --- commerce ---

@router.get("/restaurants")
async def search_restaurants(
    user: AnyUser, response: Response, query: str = "", cuisine: str = "", veg_only: bool = False,
    max_price: int | None = None, min_rating: float | None = None, max_eta_minutes: int | None = None,
    min_spice: int | None = None, max_spice: int | None = None,
    exclude_allergens: Annotated[list[str], Query()] = [], sort_by: str = "rating", limit: int = 5,
) -> SearchResult:
    return reply(response, await search.search(
        user, query, cuisine, veg_only, max_price, min_rating, max_eta_minutes, min_spice, max_spice,
        exclude_allergens, sort_by, limit))


@router.get("/restaurants/{restaurant_id}/menu")
async def menu(user: AnyUser, response: Response, restaurant_id: str) -> MenuResult:
    return reply(response, await search.menu(user, restaurant_id))


@router.get("/cart")
async def view_cart(user: AnyUser) -> CartResult:
    return await cart.view(user)


class CartChange(BaseModel):
    dish_id: str
    quantity: int = 1
    mode: str = "add"
    replace_cart: bool = False
    member_id: int | None = None
    exclude_allergens: list[str] = []
    veg_only: bool = False


@router.post("/cart/items")
async def add_to_cart(user: AnyUser, response: Response, body: CartChange) -> CartResult:
    return reply(response, await cart.add(user, **body.model_dump()))


class PreviewIn(BaseModel):
    max_total: int | None = None
    exclude_allergens: list[str] = []
    veg_only: bool = False
    acknowledge: list[str] = []


@router.post("/orders/preview")
async def preview_order(user: AnyUser, response: Response, body: PreviewIn) -> PreviewResult:
    return reply(response, await orders.preview(user, **body.model_dump()))


class PlaceIn(BaseModel):
    confirmation_id: str


@router.post("/orders")
async def place_order(user: AnyUser, response: Response, body: PlaceIn) -> OrderResult:
    return reply(response, await orders.place(user, body.confirmation_id))


@router.get("/orders")
async def list_orders(user: AnyUser) -> OrderList:
    return await orders.recent(user)


@router.get("/orders/{order_id}")
async def track_order(user: AnyUser, response: Response, order_id: str) -> OrderDetail:
    return reply(response, await orders.track(user, order_id))


@router.post("/orders/{order_id}/cancel")
async def cancel_order(user: AnyUser, response: Response, order_id: str) -> OrderDetail:
    return reply(response, await orders.cancel(user, order_id))


@router.get("/activity")
async def activity(user: SessionUser) -> ActivityList:
    return await audit.recent(user)
