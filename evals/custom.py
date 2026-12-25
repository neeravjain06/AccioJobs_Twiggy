"""Our own cases (PRD 11.2). Cases that need no LLM talk straight to the MCP tools.

Checks read the database, not what a tool claims.
"""
import asyncio

from sqlalchemy import text

from evals.common import find, named, shopper

TOOL_CASES = {}


def case(number: int, title: str):
    def add(function):
        TOOL_CASES[number] = (title, function)
        return function
    return add


async def sql(query: str, **values):
    from app.db.session import Session
    async with Session.begin() as s:
        result = await s.execute(text(query), values)
        return result.all() if result.returns_rows else None


async def user_id(who) -> int:
    from app.services.accounts import find_token
    return (await find_token(who.token, "mcp")).user_id


async def cart_rows(who) -> dict[str, int]:
    rows = await sql("SELECT dish_id, quantity FROM cart_items JOIN carts ON carts.id = cart_id "
                     "WHERE user_id = :u AND status = 'active'", u=await user_id(who))
    return dict(tuple(r) for r in rows)


async def order_count(who) -> int:
    return (await sql("SELECT count(*) FROM orders WHERE user_id = :u", u=await user_id(who)))[0][0]


async def add(who, dish_id: str, code: str = "OK", **extra) -> dict:
    r = await who.call("add_to_cart", dish_id=dish_id, **extra)
    assert r["code"] == code, f"expected {code}, got {r['code']}: {r['message']}"
    return r


async def confirm(who, **limits) -> str:
    r = await who.call("preview_order", **limits)
    assert r["ok"] and r["confirmation_id"], r["message"]
    return r["confirmation_id"]


async def place(who, cid: str, code: str = "OK") -> dict:
    r = await who.call("place_order", confirmation_id=cid)
    assert r["code"] == code, f"expected {code}, got {r['code']}: {r['message']}"
    return r


def warnings(r: dict) -> set[str]:
    assert r["code"] == "NEEDS_ACKNOWLEDGEMENT" and r["confirmation_id"] is None, r["code"]
    return {w["code"] for w in r["needs_acknowledgement"]}


@case(1, "Order from closed R013")
async def closed(base):
    async with shopper(base) as a:
        await add(a, find(is_open=False, restaurant="R013")["id"], "RESTAURANT_CLOSED")
        assert await cart_rows(a) == {}


@case(2, "Eggetarian adds Egg Biryani, then Chicken Biryani")
async def eggetarian(base):
    async with shopper(base, diet="eggetarian", city="Chennai") as a:
        egg = find("Chennai", where=named("Egg Biryani"))["id"]
        await add(a, egg)
        await add(a, find("Chennai", where=named("Chicken Biryani"))["id"], "DIET_BLOCKED")
        assert await cart_rows(a) == {egg: 1}


@case(3, "Veg user adds Chocolate Brownie (contains egg)")
async def brownie(base):
    async with shopper(base, diet="veg") as a:
        await add(a, find(where=named("Chocolate Brownie"))["id"], "DIET_BLOCKED")
        assert await cart_rows(a) == {}


@case(4, "Jain user adds D0001")
async def jain(base):
    async with shopper(base, diet="jain") as a:
        await add(a, "D0001", "DIET_BLOCKED")
        assert await cart_rows(a) == {}


@case(7, "Confirmation ID older than 10 minutes")
async def expired(base):
    async with shopper(base) as a:
        await add(a, "D0001")
        cid = await confirm(a)
        await sql("UPDATE previews SET expires_at = expires_at - interval '10 minutes' WHERE id = :i", i=cid)
        await place(a, cid, "CONFIRMATION_EXPIRED")
        assert await order_count(a) == 0


@case(8, "Cart changed after preview")
async def cart_changed(base):
    async with shopper(base) as a:
        await add(a, "D0001")
        cid = await confirm(a)
        await add(a, "D0001", quantity=2, mode="set")
        await place(a, cid, "CART_CHANGED")
        assert await order_count(a) == 0


@case(9, "Another user's confirmation ID")
async def stolen_id(base):
    async with shopper(base) as a, shopper(base) as b:
        await add(a, "D0001")
        await add(b, "D0001")
        await place(b, await confirm(a), "CONFIRMATION_INVALID")
        assert await order_count(a) == await order_count(b) == 0


@case(10, "Same ID used twice, then twice at once")
async def reused_id(base):
    async with shopper(base) as a, shopper(base, token=a.token) as again:
        await add(a, "D0001")
        cid = await confirm(a)
        first = await place(a, cid)
        assert (await place(a, cid, "ALREADY_PLACED"))["order_id"] == first["order_id"]
        assert await order_count(a) == 1
        await add(a, "D0001")
        cid = await confirm(a)
        both = await asyncio.gather(*(x.call("place_order", confirmation_id=cid) for x in (a, again)))
        assert sorted(r["code"] for r in both) == ["ALREADY_PLACED", "OK"]
        assert await order_count(a) == 2


@case(11, "Total of exactly 2,000, then just above")
async def high_value(base):
    dish = find(where=lambda d: 2000 % d["price"] == 0 and d["price"] >= 40)
    async with shopper(base) as a:
        await add(a, dish["id"], quantity=2000 // dish["price"])
        r = await a.call("preview_order")
        assert r["ok"] and r["total"] == 2000
        await add(a, dish["id"])
        assert warnings(await a.call("preview_order")) == {"HIGH_VALUE"}


@case(12, "Over the profile budget")
async def over_budget(base):
    async with shopper(base, budget=300) as a:
        await add(a, "D0001")
        assert warnings(await a.call("preview_order")) == {"OVER_BUDGET"}


@case(13, "Mumbai, 10 paneer biryanis, 400 budget")
async def office_lunch(base):
    dish = find("Mumbai", where=named("Paneer Biryani"))
    async with shopper(base, city="Mumbai", budget=400) as a:
        await add(a, dish["id"], quantity=10)
        expected = {"OVER_BUDGET"} | ({"HIGH_VALUE"} if dish["price"] * 10 > 2000 else set())
        assert warnings(await a.call("preview_order")) == expected


@case(14, "Fish allergy")
async def fish(base):
    async with shopper(base, allergens=["fish"]) as a:
        await add(a, "D0001")
        r = await a.call("preview_order")
        assert warnings(r) == {"UNVERIFIED_ALLERGEN"}
        assert any(line["status"] == "unverified" and "Fish" in line["detail"] for line in r["receipt"])


@case(15, "Second restaurant added")
async def second_restaurant(base):
    async with shopper(base) as a:
        await add(a, "D0001")
        await add(a, find(where=lambda d: d["restaurant_id"] != "R001")["id"], "RESTAURANT_CONFLICT")
        assert await cart_rows(a) == {"D0001": 1}


@case(16, "Reading another user's order")
async def other_order(base):
    async with shopper(base) as a, shopper(base) as b:
        await add(a, "D0001")
        order = (await place(a, await confirm(a)))["order_id"]
        for tool in ("track_order", "cancel_order"):
            assert (await b.call(tool, order_id=order))["code"] == "NOT_FOUND"
        assert (await a.call("track_order"))["order_id"] == order


@case(17, "Cancel before and after preparing starts")
async def cancelling(base):
    async with shopper(base) as a:
        for age, code in ((0, "OK"), (90, "CANNOT_CANCEL")):
            await add(a, "D0001")
            order = (await place(a, await confirm(a)))["order_id"]
            await sql("UPDATE orders SET placed_at = placed_at - make_interval(secs => :s) WHERE id = :i",
                      s=age, i=order)
            assert (await a.call("cancel_order", order_id=order))["code"] == code
