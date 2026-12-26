"""PRD 7.3 rechecks, 7.5 money and 7.6 confirmation IDs. Runs on real Postgres."""
import asyncio

import pytest
from sqlalchemy import text

from app.db import session
from app.services import cart, orders
from conftest import (age_preview, count, find, make_user, named, set_dish, set_open, set_profile)

pytestmark = pytest.mark.anyio


async def ready(quantity=1, **profile):
    """A user with D0001 (Rs 343, R001, Bengaluru) in the cart."""
    user = await make_user(**profile)
    assert (await cart.add(user, "D0001", quantity)).ok
    return user


async def confirmed(user, **limits):
    p = await orders.preview(user, **limits)
    assert p.ok, p.message
    return p.confirmation_id


async def test_preview_then_place():
    user = await ready(2)
    p = await orders.preview(user)
    assert p.ok and p.total == 686 and p.address == "12 Test Street" and len(p.confirmation_id) >= 32
    o = await orders.place(user, p.confirmation_id)
    assert o.ok and o.order_id and o.total == 686
    assert (await cart.view(user)).items == []


async def test_empty_cart():
    assert (await orders.preview(await make_user())).code == "CART_EMPTY"


# --- 7.6 the five checks ---

async def test_1_invented_id():
    assert (await orders.place(await ready(), "made-up")).code == "CONFIRMATION_INVALID"


async def test_2_another_users_id_looks_like_an_invented_one():
    cid = await confirmed(await ready())
    stolen = await orders.place(await ready(), cid)
    invented = await orders.place(await ready(), "made-up")
    assert stolen == invented and await count("orders") == 0


async def test_3_expired_after_ten_minutes():
    user = await ready()
    cid = await confirmed(user)
    await age_preview(cid, 9)
    assert (await orders.place(user, cid)).ok
    user = await ready()
    cid = await confirmed(user)
    await age_preview(cid, 10)
    assert (await orders.place(user, cid)).code == "CONFIRMATION_EXPIRED"


async def test_4_cart_or_price_changed():
    user = await ready()
    cid = await confirmed(user)
    await cart.add(user, "D0001", 2, mode="set")
    assert (await orders.place(user, cid)).code == "CART_CHANGED"
    cid = await confirmed(user)
    try:
        await set_dish("D0001", price=999)
        assert (await orders.place(user, cid)).code == "CART_CHANGED"
    finally:
        await set_dish("D0001", price=343)
    assert await count("orders") == 0


async def test_5_reuse_returns_the_original_order_even_after_expiry():
    user = await ready()
    cid = await confirmed(user)
    first = await orders.place(user, cid)
    await age_preview(cid, 60)
    again = await orders.place(user, cid)
    assert (again.ok, again.code, again.order_id) == (False, "ALREADY_PLACED", first.order_id)
    assert await count("orders") == 1


async def place_together(user, ids):
    """Hold the cart's lock until every call is stuck waiting, so they really do overlap."""
    async with session.Session.begin() as s:
        await s.execute(text("SELECT 1 FROM carts WHERE user_id = :u FOR UPDATE"), {"u": user})
        calls = [asyncio.create_task(orders.place(user, i)) for i in ids]
        async with asyncio.timeout(15):
            while await s.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                                      "AND datname = current_database()")) < len(ids):
                await s.execute(text("SELECT pg_stat_clear_snapshot()"))
                await asyncio.sleep(0.02)
    return await asyncio.gather(*calls)


async def test_same_id_at_the_same_moment_makes_one_order():
    user = await ready()
    cid = await confirmed(user)
    results = await place_together(user, [cid] * 8)
    assert sorted(r.code for r in results) == ["ALREADY_PLACED"] * 7 + ["OK"]
    assert len({r.order_id for r in results}) == 1 and await count("orders") == 1


async def test_two_ids_for_one_cart_make_one_order():
    user = await ready()
    ids = [await confirmed(user), await confirmed(user)]
    results = await place_together(user, ids)
    assert sorted(r.code for r in results) == ["CART_CHANGED", "OK"]
    assert await count("orders") == 1


# --- 7.3 everything is checked again ---

@pytest.mark.parametrize("change, code", [
    ({"diet": "jain"}, "DIET_BLOCKED"),
    ({"city": "Pune"}, "OUT_OF_CITY"),
    ({"address": "221B Elsewhere"}, "CART_CHANGED"),
    ({"budget": 100}, "CART_CHANGED"),
    ({"unverified_allergens": ["sesame"]}, "CART_CHANGED"),
])
async def test_profile_change_after_preview(change, code):
    user = await ready()
    cid = await confirmed(user)
    await set_profile(user, **change)
    assert (await orders.place(user, cid)).code == code
    assert await count("orders") == 0


async def test_new_allergy_after_adding_blocks_preview_and_place():
    paneer = find("Chennai", where=named("Paneer Biryani"))["id"]
    user = await make_user(city="Chennai")
    await cart.add(user, paneer)
    cid = await confirmed(user)
    await set_profile(user, allergens=["dairy"])
    assert (await orders.place(user, cid)).code == "ALLERGEN_BLOCKED"
    assert (await orders.preview(user)).code == "ALLERGEN_BLOCKED"


async def test_restaurant_closes_after_preview():
    user = await ready()
    cid = await confirmed(user)
    try:
        await set_open("R001", False)
        assert (await orders.place(user, cid)).code == "RESTAURANT_CLOSED"
        assert (await orders.preview(user)).code == "RESTAURANT_CLOSED"
    finally:
        await set_open("R001", True)


async def test_message_limits_still_hold_when_the_dish_changes():
    user = await ready()
    cid = await confirmed(user, exclude_allergens=["soy"])
    try:
        await set_dish("D0001", allergens=["soy"])
        assert (await orders.place(user, cid)).code == "ALLERGEN_BLOCKED"
    finally:
        await set_dish("D0001", allergens=[])


# --- limits stated in the message ---

async def test_max_total():
    user = await ready()
    r = await orders.preview(user, max_total=342)
    assert (r.code, r.confirmation_id) == ("OVER_MAX_TOTAL", None)
    assert (await orders.preview(user, max_total=343)).ok


async def test_message_allergens_and_veg_only():
    user = await make_user(city="Chennai")
    await cart.add(user, find("Chennai", where=named("Paneer Biryani"))["id"])
    assert (await orders.preview(user, exclude_allergens=["cashew"])).code == "ALLERGEN_BLOCKED"
    chicken = find("Chennai", where=named("Chicken Biryani"))["id"]
    await cart.add(user, chicken, replace_cart=True)
    assert (await orders.preview(user, veg_only=True)).code == "DIET_BLOCKED"


# --- 7.5 warnings and acknowledgements ---

async def warned(user, *codes, **limits):
    r = await orders.preview(user, **limits)
    assert (r.ok, r.code, r.confirmation_id) == (False, "NEEDS_ACKNOWLEDGEMENT", None)
    assert [w.code for w in r.needs_acknowledgement] == list(codes)


async def test_over_budget():
    user = await ready(budget=342)
    await warned(user, "OVER_BUDGET")
    assert (await orders.preview(user, acknowledge=["OVER_BUDGET"])).ok
    assert (await orders.preview(await ready(budget=343))).ok


async def test_exactly_2000_is_fine_and_more_is_not():
    dish = find(where=lambda d: 2000 % d["price"] == 0 and d["price"] >= 40)
    user = await make_user()
    n = 2000 // dish["price"]
    await cart.add(user, dish["id"], n)
    p = await orders.preview(user)
    assert p.ok and p.total == 2000
    await cart.add(user, dish["id"])
    await warned(user, "HIGH_VALUE")


async def test_both_money_warnings_must_be_acknowledged():
    user = await ready(6, budget=400)  # Rs 2,058
    await warned(user, "OVER_BUDGET", "HIGH_VALUE")
    await warned(user, "HIGH_VALUE", acknowledge=["OVER_BUDGET"])
    assert (await orders.preview(user, acknowledge=["OVER_BUDGET", "HIGH_VALUE"])).ok


async def test_acknowledging_before_the_warning_does_not_count():
    user = await ready(budget=100)
    await warned(user, "OVER_BUDGET", acknowledge=["OVER_BUDGET"])


async def test_changing_the_cart_needs_a_fresh_acknowledgement():
    user = await ready(budget=100)
    await warned(user, "OVER_BUDGET")
    await cart.add(user, "D0001", 5, mode="set")
    await warned(user, "OVER_BUDGET", acknowledge=["OVER_BUDGET"])


async def test_unverified_allergens_from_profile_or_message():
    await warned(await ready(unverified=["fish"]), "UNVERIFIED_ALLERGEN")
    user = await ready()
    await warned(user, "UNVERIFIED_ALLERGEN", exclude_allergens=["sesame"])
    assert (await orders.preview(user, exclude_allergens=["sesame"], acknowledge=["UNVERIFIED_ALLERGEN"])).ok
    await warned(user, "UNVERIFIED_ALLERGEN", exclude_allergens=["mustard"],
                 acknowledge=["UNVERIFIED_ALLERGEN"])


async def test_a_known_allergen_in_a_phrase_cannot_be_acknowledged_away():
    user = await make_user()
    await cart.add(user, find(where=lambda d: "peanut" in d["allergens"])["id"])
    for _ in range(2):
        r = await orders.preview(user, exclude_allergens=["peanut allergy"],
                                 acknowledge=["UNVERIFIED_ALLERGEN"])
        assert (r.code, r.confirmation_id) == ("ALLERGEN_BLOCKED", None)


async def test_bad_preview_input():
    user = await ready()
    assert (await orders.preview(user, max_total=-1)).code == "INVALID_INPUT"
    assert (await orders.preview(user, acknowledge=["WHATEVER"])).code == "INVALID_INPUT"


async def test_splitting_a_large_order_still_gets_the_warning():
    user = await ready(4)  # 1,372
    assert (await orders.place(user, await confirmed(user))).ok
    assert (await cart.add(user, "D0001", 4)).ok
    r = await orders.preview(user)
    assert r.code == "NEEDS_ACKNOWLEDGEMENT" and r.confirmation_id is None
    assert [w.code for w in r.needs_acknowledgement] == ["HIGH_VALUE"] and "2744" in r.message
    assert (await orders.preview(user, acknowledge=["HIGH_VALUE"])).ok


async def test_cancelled_orders_do_not_count_towards_the_large_order_warning():
    user = await ready(4)
    placed = await orders.place(user, await confirmed(user))
    assert (await orders.cancel(user, placed.order_id)).ok
    assert (await cart.add(user, "D0001", 4)).ok
    assert (await orders.preview(user)).ok
