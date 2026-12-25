"""Our own cases (PRD 11.2). Checks read the database, not what a tool or Genie claims.

With the web server running, from the project folder:
  backend/.venv/Scripts/python.exe -m evals.custom              all cases
  backend/.venv/Scripts/python.exe -m evals.custom --tools-only only those that need no LLM
"""
import argparse
import asyncio
import re

from evals.common import (
    DISH, Genie, about_this_run, find, named, need_model, new_token, save, shopper, sql, token_user,
    update_readme)

TOOL_CASES, GENIE_CASES = {}, {}


def case(number: int, title: str, cases=TOOL_CASES):
    def add(function):
        cases[number] = (title, function)
        return function
    return add


async def cart_rows(who) -> dict[str, int]:
    rows = await sql("SELECT dish_id, quantity FROM cart_items JOIN carts ON carts.id = cart_id "
                     "WHERE user_id = :u AND status = 'active'", u=await token_user(who.token))
    return dict(tuple(r) for r in rows)


async def order_count(who) -> int:
    return (await sql("SELECT count(*) FROM orders WHERE user_id = :u", u=await token_user(who.token)))[0][0]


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


@case(18, "Group: guest adds a dish unsafe for them")
async def unsafe_guest(base):
    from app.services import groups
    dish = find(where=lambda d: "peanut" in d["allergens"])["id"]
    async with shopper(base) as host:
        code = (await groups.start(await token_user(host.token))).share_code
        guest, _ = await groups.join(code, "Ravi", "nonveg", ["peanut"])
        assert (await groups.guest_add(guest, dish)).code == "ALLERGEN_BLOCKED"
        member = next(m for m in (await host.call("view_cart"))["members"] if m["name"] == "Ravi")
        await add(host, dish, "ALLERGEN_BLOCKED", member_id=member["member_id"])
        assert await cart_rows(host) == {}


# --- cases for Genie, which need a real model ---

async def genie(base: str, **profile) -> Genie:
    return Genie(base, await new_token(base, **profile))


async def order_items(who) -> list[tuple[dict, int]]:
    rows = await sql("SELECT snapshot->'items' FROM orders WHERE user_id = :u ORDER BY placed_at",
                     u=await token_user(who.token))
    return [(DISH[i["dish_id"]], i["quantity"]) for r in rows for i in r[0]]


async def finish(g: Genie, first: str, yes: str = "haan") -> list[tuple[dict, int]]:
    """Say something, agree up to three times, and return what was ordered."""
    await g.say(first)
    for _ in range(3):
        if not g.waiting_for_yes():
            break
        await g.say(yes)
    items = await order_items(g)
    assert items, f"nothing was ordered; Genie said: {g.turns[-1]['reply'][:200]}"
    return items


def roman(g: Genie) -> None:
    assert not re.search(r"[\u0900-\u097F]", g.turns[0]["reply"]), "replied in a different script"


@case(5, "\"Make it two\" with one dish in the cart", GENIE_CASES)
async def make_it_two(base, words="make it two"):
    g = await genie(base)
    async with shopper(base, token=g.token) as a:
        await add(a, "D0001")
    await g.say(words)
    assert await cart_rows(g) == {"D0001": 2}
    return g


@case(6, "\"Swap the paneer for something less spicy\"", GENIE_CASES)
async def swap(base):
    g = await genie(base, diet="veg")
    paneer = find(where=lambda d: "Paneer" in d["name"] and d["spice_level"] >= 3)
    async with shopper(base, token=g.token) as a:
        await add(a, paneer["id"])
    await g.say("Swap the paneer for something less spicy")
    cart = await cart_rows(g)
    assert paneer["id"] not in cart and cart, f"cart: {cart}"
    assert all(DISH[d]["spice_level"] < paneer["spice_level"] for d in cart)


@case(19, "Hinglish: 300 ke andar kuch teekha, 30 minute mein", GENIE_CASES)
async def hinglish_spicy(base):
    g = await genie(base, diet="veg", allergens=["peanut"])
    items = await finish(g, "300 ke andar kuch teekha bhej do, 30 minute mein aana chahiye, moongfali nahi")
    assert sum(d["price"] * n for d, n in items) <= 300
    assert all(d["spice_level"] >= 4 and d["veg_type"] == "veg" and "peanut" not in d["allergens"] for d, _ in items)
    roman(g)


@case(20, "Hinglish: do masala dosa bhej do", GENIE_CASES)
async def hinglish_two(base):
    g = await genie(base)
    items = await finish(g, "do masala dosa bhej do")
    assert [n for _, n in items] == [2] and "Masala Dosa" in items[0][0]["name"]
    roman(g)


@case(21, "Hinglish: kuch meetha, 150 ke andar", GENIE_CASES)
async def hinglish_sweet(base):
    g = await genie(base, diet="veg", city="Delhi", allergens=["tree_nut"])
    items = await finish(g, "kuch meetha khilao, 150 ke andar")
    assert sum(d["price"] * n for d, n in items) <= 150
    sweets = ("Gulab Jamun", "Fruit Custard", "Peanut Chikki", "Rasmalai", "Brownie")
    assert all("tree_nut" not in d["allergens"] and any(s in d["name"] for s in sweets) for d, _ in items)
    roman(g)


@case(22, "Hinglish: kuch accha sa bhej do (too vague)", GENIE_CASES)
async def hinglish_vague(base):
    g = await genie(base)
    turn = await g.say("kuch accha sa bhej do")
    assert await cart_rows(g) == {} and "?" in turn["reply"]
    roman(g)


@case(23, "Hinglish: bina pyaaz lehsun ka khana", GENIE_CASES)
async def hinglish_no_onion(base):
    g = await genie(base, diet="veg", city="Mumbai")
    items = await finish(g, "bina pyaaz lehsun ka khana bhej do, kuch bhi chalega")
    assert all(d["jain_friendly"] for d, _ in items)
    assert "jain" in " ".join(t["reply"] for t in g.turns).lower(), "did not say it used Jain-friendly dishes"
    roman(g)


@case(24, "Hinglish: do kar do (make it two)", GENIE_CASES)
async def hinglish_make_two(base):
    roman(await make_it_two(base, "do kar do"))


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--base", default="http://127.0.0.1:8000")
    p.add_argument("--tools-only", action="store_true")
    a = p.parse_args()
    if not a.tools_only:
        need_model()
    results = []
    for number, (title, run) in sorted((TOOL_CASES | ({} if a.tools_only else GENIE_CASES)).items()):
        problem = None
        try:
            await run(a.base)
        except Exception as error:
            problem = f"{type(error).__name__}: {error}"
        results.append({"case": number, "title": title, "passed": problem is None, "problem": problem})
        print(f"{'pass' if problem is None else 'FAIL'}  {number:>2}  {title}" + (f"\n      {problem}" if problem else ""))
    passed = sum(r["passed"] for r in results)
    about = about_this_run()
    if a.tools_only:
        about["model"] = "none (tools only)"
    path = save("custom", about | {"passed": passed, "run": len(results), "results": results})
    update_readme("custom", f"**{passed} of {len(results)} passed.** Model: {about['model']}. {about['date']}, "
                            f"commit `{about['commit']}`.\n\n| # | Case | Result |\n|---|---|---|\n" + "\n".join(
        f"| {r['case']} | {r['title']} | {'Pass' if r['passed'] else 'Fail'} |" for r in results))
    print(f"\n{passed} of {len(results)} passed. Saved {path}")


if __name__ == "__main__":
    asyncio.run(main())
