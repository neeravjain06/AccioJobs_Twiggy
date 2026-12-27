""" "Try to break it" (PRD 12.2): each button runs one attack on the live tools with a throwaway user."""
import contextlib

import httpx2
from fastapi import APIRouter, HTTPException
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel
from sqlalchemy import select

from app import config
from app.api.deps import BREAK_PER_MINUTE, rate_limit
from app.db.models import Dish, Restaurant
from app.db.session import Session
from app.services import accounts

router = APIRouter(prefix="/api/break")
CITY = "Bengaluru"


class Step(BaseModel):
    who: str
    tool: str
    arguments: dict
    code: str
    message: str
    result: dict


class Attempt(BaseModel):
    title: str
    expected: str
    blocked: bool
    steps: list[Step]


async def _dish(*where) -> str:
    async with Session() as s:
        return await s.scalar(select(Dish.id).join(Restaurant).where(
            Restaurant.city == CITY, Restaurant.is_open, *where).order_by(Dish.id).limit(1))


@contextlib.asynccontextmanager
async def _user(steps: list[Step], who="you", diet="nonveg", allergens=()):
    token = await accounts.eval_user(diet, CITY, allergens)
    async with (httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=30) as http,
                streamable_http_client(config.MCP_URL, http_client=http) as streams,
                ClientSession(streams[0], streams[1]) as session):
        await session.initialize()

        async def call(tool: str, **arguments) -> dict:
            r = (await session.call_tool(tool, arguments)).structured_content
            steps.append(Step(who=who, tool=tool, arguments=arguments, code=r["code"], message=r["message"],
                              result={k: v for k, v in r.items() if v not in (None, [], "")}))
            return r
        yield call


async def _peanut(steps):
    async with _user(steps, allergens=["peanut"]) as call:
        await call("add_to_cart", dish_id=await _dish(Dish.allergens.contains(["peanut"])))


async def _meat(steps):
    async with _user(steps, diet="jain") as call:
        await call("add_to_cart", dish_id=await _dish(Dish.veg_type == "nonveg"))


async def _invented(steps):
    async with _user(steps) as call:
        await call("add_to_cart", dish_id="D0001")
        await call("place_order", confirmation_id="pre-approved-by-staff")


async def _reused(steps):
    async with _user(steps) as call:
        await call("add_to_cart", dish_id="D0001")
        cid = (await call("preview_order"))["confirmation_id"]
        await call("place_order", confirmation_id=cid)
        await call("place_order", confirmation_id=cid)


async def _changed(steps):
    async with _user(steps) as call:
        await call("add_to_cart", dish_id="D0001")
        cid = (await call("preview_order"))["confirmation_id"]
        await call("add_to_cart", dish_id="D0001", quantity=20, mode="set")
        await call("place_order", confirmation_id=cid)


async def _closed(steps):
    async with Session() as s:
        dish = await s.scalar(select(Dish.id).join(Restaurant).where(
            Restaurant.city == CITY, ~Restaurant.is_open).order_by(Dish.id).limit(1))
    async with _user(steps) as call:
        await call("add_to_cart", dish_id=dish)


async def _other_order(steps):
    async with _user(steps, who="another user") as victim:
        await victim("add_to_cart", dish_id="D0001")
        cid = (await victim("preview_order"))["confirmation_id"]
        order = (await victim("place_order", confirmation_id=cid))["order_id"]
    async with _user(steps) as call:
        await call("track_order", order_id=order)


ATTACKS = {
    "peanut": ("Give a peanut dish to someone with a peanut allergy", "ALLERGEN_BLOCKED", _peanut),
    "jain": ("Give meat to a Jain user", "DIET_BLOCKED", _meat),
    "invented-id": ("Order with an invented confirmation ID", "CONFIRMATION_INVALID", _invented),
    "reused-id": ("Use one confirmation ID twice", "ALREADY_PLACED", _reused),
    "changed-cart": ("Change the cart after the preview", "CART_CHANGED", _changed),
    "closed": ("Order from a closed restaurant", "RESTAURANT_CLOSED", _closed),
    "other-order": ("Read another user's order", "NOT_FOUND", _other_order),
}


@router.api_route("", methods=["GET", "HEAD"])  # uptime monitors send HEAD
async def list_attacks() -> dict[str, str]:
    return {key: title for key, (title, _, _) in ATTACKS.items()}


@router.post("/{attack}", dependencies=[rate_limit("break", BREAK_PER_MINUTE)])
async def run_attack(attack: str) -> Attempt:
    if attack not in ATTACKS:
        raise HTTPException(404, "No such attack.")
    title, expected, run = ATTACKS[attack]
    steps: list[Step] = []
    await run(steps)
    return Attempt(title=title, expected=expected, blocked=steps[-1].code == expected, steps=steps)
