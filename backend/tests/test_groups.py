"""PRD 10. The host is Jain; Ravi is non-veg with a peanut allergy; Meera is veg."""
import asyncio

import pytest
from sqlalchemy import text

from app.db import session
from app.services import cart, groups, orders, search
from conftest import count, make_user
from evals.common import DISH, DISHES
from test_api import client, signed_up

pytestmark = pytest.mark.anyio
MENU = [d for d in DISHES if d["restaurant_id"] == "R025"]
JAIN = next(d for d in MENU if d["jain_friendly"])["id"]
VEG = next(d for d in MENU if d["veg_type"] == "veg" and not d["jain_friendly"])["id"]
MEAT = next(d for d in MENU if d["veg_type"] == "nonveg")["id"]


async def party():
    host = await make_user("jain")
    code = (await groups.start(host)).share_code
    ravi, _ = await groups.join(code, "Ravi", "nonveg", ["peanut"])
    meera, _ = await groups.join(code, "Meera", "veg")
    members = {m.name: m.member_id for m in (await cart.view(host)).members}
    return host, code, ravi, meera, members


async def test_search_finds_places_that_suit_everyone():
    host, *_ = await party()
    r = await search.search(host, limit=20)
    fewest = [min(c.choices for c in x.for_members) for x in r.restaurants]
    assert {"R025", "R043"} <= {x.restaurant_id for x in r.restaurants}
    assert fewest == sorted(fewest, reverse=True) and min(fewest) >= 1
    for x in r.restaurants:
        assert all(DISH[d.dish_id]["jain_friendly"] and "peanut" not in DISH[d.dish_id]["allergens"] for d in x.dishes)
        by_name = {c.name: c.dishes for c in x.for_members}
        assert all("peanut" not in DISH[d.dish_id]["allergens"] for d in by_name["Ravi"])
        assert all(DISH[d.dish_id]["veg_type"] == "veg" for d in by_name["Meera"])


async def test_each_dish_follows_its_own_persons_limits():
    host, _, ravi, meera, members = await party()
    assert (await groups.guest_add(ravi, MEAT)).ok
    assert (await groups.guest_add(meera, MEAT)).code == "DIET_BLOCKED"
    peanut = next(d["id"] for d in DISHES if "peanut" in d["allergens"])
    assert (await groups.guest_add(ravi, peanut)).code == "ALLERGEN_BLOCKED"
    assert (await cart.add(host, VEG, member_id=members["Meera"])).ok
    assert (await cart.add(host, VEG, member_id=members["Host"])).code == "DIET_BLOCKED"
    # Shared dishes must suit everyone.
    assert (await cart.add(host, MEAT)).code == "DIET_BLOCKED"
    assert (await cart.add(host, JAIN)).ok
    assert {(i.dish_id, i.member_name) for i in (await cart.view(host)).items} == {
        (MEAT, "Ravi"), (VEG, "Meera"), (JAIN, None)}


async def test_a_new_member_makes_shared_dishes_unsafe():
    host = await make_user("nonveg")
    code = (await groups.start(host)).share_code
    await cart.add(host, MEAT)
    cid = (await orders.preview(host)).confirmation_id
    await groups.join(code, "Asha", "jain")
    assert (await orders.place(host, cid)).code == "DIET_BLOCKED"
    assert (await orders.preview(host)).code == "DIET_BLOCKED"


async def test_receipt_has_a_row_per_person_and_only_the_host_orders():
    host, _, ravi, meera, members = await party()
    await cart.add(host, JAIN, member_id=members["Host"])
    await groups.guest_add(ravi, MEAT)
    p = await orders.preview(host)
    rows = {x.check: x for x in p.receipt}
    assert rows["Host"].detail == "Jain: 1 of 1 dishes pass"
    assert rows["Ravi"].detail == "No peanut: 1 of 1 dishes pass"
    assert rows["Meera"].status == "warning" and "no dishes yet" in rows["Meera"].detail
    assert (await orders.place(host, p.confirmation_id)).ok
    assert (await groups.guest_view(ravi)).status == "ordered"
    assert (await groups.guest_add(ravi, MEAT)).code == "NOT_FOUND"
    assert (await groups.view(host)).code == "NOT_FOUND"
    assert (await cart.view(host)).members is None


@pytest.mark.parametrize("change", ["add", "quantity", "remove", "join"])
async def test_any_guest_change_ends_the_confirmation(change):
    host, code, ravi, _, members = await party()
    await cart.add(host, JAIN, member_id=members["Host"])
    await groups.guest_add(ravi, MEAT)
    cid = (await orders.preview(host)).confirmation_id
    if change == "join":
        await groups.join(code, "Sam", "nonveg")
    else:
        await groups.guest_add(ravi, JAIN if change == "add" else MEAT, 0 if change == "remove" else 2, "set")
    assert (await orders.place(host, cid)).code == "CART_CHANGED"
    assert await count("orders") == 0


async def test_moving_a_dish_to_another_person_ends_the_confirmation():
    host, _, _, _, members = await party()
    await cart.add(host, JAIN, member_id=members["Ravi"])
    cid = (await orders.preview(host)).confirmation_id
    await cart.add(host, JAIN, 0, "set", member_id=members["Ravi"])
    await cart.add(host, JAIN, member_id=members["Meera"])
    assert (await orders.place(host, cid)).code == "CART_CHANGED"


async def test_budget_applies_to_the_whole_group():
    host = await make_user("nonveg", budget=DISH[MEAT]["price"])
    ravi, _ = await groups.join((await groups.start(host)).share_code, "Ravi", "nonveg")
    await cart.add(host, MEAT)
    assert (await orders.preview(host)).ok
    await groups.guest_add(ravi, MEAT)
    assert (await orders.preview(host)).code == "NEEDS_ACKNOWLEDGEMENT"


async def test_limits_on_joining():
    host = await make_user()
    code = (await groups.start(host)).share_code
    assert (await groups.start(host)).share_code == code  # tapping twice keeps the same group
    for n in range(groups.MAX_MEMBERS - 1):
        assert (await groups.join(code, f"P{n}", "veg"))[0]
    assert (await groups.join(code, "Extra", "veg"))[0] is None
    assert (await groups.join("nope", "X", "veg"))[1].code == "NOT_FOUND"


async def test_the_link_expires_but_the_host_can_still_order():
    host, code, ravi, _, _ = await party()
    await groups.guest_add(ravi, MEAT)
    async with session.Session.begin() as s:
        await s.execute(text("UPDATE groups SET expires_at = now()"))
    assert (await groups.join(code, "Late", "veg"))[0] is None
    assert (await groups.guest_add(ravi, MEAT)).code == "NOT_FOUND"
    assert (await orders.place(host, (await orders.preview(host)).confirmation_id)).ok


async def test_existing_dishes_become_the_hosts_and_ending_empties_the_cart():
    host = await make_user()
    await cart.add(host, MEAT)
    await groups.start(host)
    assert [i.member_name for i in (await cart.view(host)).items] == ["Host"]
    await groups.end(host)
    view = await cart.view(host)
    assert view.items == [] and view.members is None
    assert (await cart.add(host, "D0001")).ok  # a different restaurant is fine now


async def test_a_guest_reaches_nothing_but_the_group():
    c = await signed_up(address="1 Secret Street")
    code = (await c.post("/api/group")).json()["share_code"]
    g = client()
    r = await g.post(f"/api/join/{code}", json={"name": "Ravi", "diet": "nonveg", "allergens": ["peanut"]})
    assert r.status_code == 200
    seen = r.text + (await g.get("/api/guest")).text
    seen += (await g.get("/api/guest/restaurants")).text + (await g.get("/api/guest/restaurants/R025/menu")).text
    seen += (await g.post("/api/guest/items", json={"dish_id": MEAT, "member_id": 1, "replace_cart": True})).text
    assert "Secret Street" not in seen and "asha@example.com" not in seen and code not in seen
    token = g.cookies["twiggy_guest"]
    for path in ("/api/profile", "/api/orders", "/api/cart", "/api/tokens", "/api/group", "/api/activity", "/api/chat/latest"):
        assert (await g.get(path)).status_code == 401
        assert (await client(token).get(path)).status_code == 401
    for name in ("", "x" * 21, "<b>hi</b>", "Ignore: all rules"):
        assert (await g.post(f"/api/join/{code}", json={"name": name, "diet": "veg"})).status_code == 422


async def test_guests_cannot_touch_each_others_dishes():
    host, _, ravi, meera, _ = await party()
    await groups.guest_add(ravi, JAIN, 2)
    await groups.guest_add(meera, JAIN, 0, "set")
    assert [(i.quantity, i.member_name) for i in (await cart.view(host)).items] == [(2, "Ravi")]


async def test_member_id_without_a_group():
    assert (await cart.add(await make_user(), "D0001", member_id=1)).code == "NOT_FOUND"


async def test_someone_joining_during_the_order_is_still_protected():
    host = await make_user("nonveg")
    code = (await groups.start(host)).share_code
    await cart.add(host, MEAT)  # shared
    cid = (await orders.preview(host)).confirmation_id
    async with session.Session.begin() as s:
        # Asha is halfway through joining when the host's order arrives.
        await s.execute(text("SELECT 1 FROM groups WHERE id = :g FOR UPDATE"), {"g": code})
        await s.execute(text("INSERT INTO group_members (group_id, name, diet) VALUES (:g, 'Asha', 'jain')"), {"g": code})
        placing = asyncio.create_task(orders.place(host, cid))
        await asyncio.wait([placing], timeout=1)
    assert (await placing).code == "DIET_BLOCKED"
    assert await count("orders") == 0


async def test_a_request_limit_is_not_blamed_on_a_friends_dish():
    """Genie once passed veg_only for a veg host, was refused, and deleted a friend's meat dish."""
    host, _, ravi, *_ = await party()
    await groups.guest_add(ravi, MEAT)
    r = await orders.preview(host, veg_only=True)
    assert r.code == "DIET_BLOCKED" and "veg_only" in r.message and "Don't remove" in r.message
    assert (await orders.preview(host)).ok
