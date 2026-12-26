import asyncio

import pytest

from app import config
from app.services import cart
from conftest import RESTAURANTS, count, find, make_user, named, set_profile

pytestmark = pytest.mark.anyio


async def test_unsafe_dishes_are_refused():
    veg = await make_user("veg", city="Chennai")
    brownie = find("Bengaluru", where=named("Chocolate Brownie"))
    assert (await cart.add(await make_user("veg"), brownie["id"])).code == "DIET_BLOCKED"
    assert (await cart.add(await make_user("jain"), "D0001")).code == "DIET_BLOCKED"
    paneer = find("Chennai", where=named("Paneer Biryani"))
    assert (await cart.add(veg, paneer["id"])).ok
    allergic = await make_user("veg", ["tree_nut"], city="Chennai")
    assert (await cart.add(allergic, paneer["id"])).code == "ALLERGEN_BLOCKED"
    assert (await cart.view(allergic)).items == []


async def test_eggetarian_gets_egg_but_not_chicken():
    user = await make_user("eggetarian", city="Chennai")
    egg = find("Chennai", where=named("Egg Biryani"))
    chicken = find("Chennai", where=named("Chicken Biryani"))
    assert (await cart.add(user, egg["id"])).ok
    assert (await cart.add(user, chicken["id"])).code == "DIET_BLOCKED"


async def test_fish_allergy_cannot_add_fish_fry():
    user = await make_user(unverified=["fish"], city="Chennai")
    fish = find("Chennai", where=named("Fish Fry"))
    assert (await cart.add(user, fish["id"])).code == "ALLERGEN_BLOCKED"


async def test_closed_restaurant_and_other_city(monkeypatch):
    user = await make_user()
    assert (await cart.add(user, find(is_open=False, restaurant="R013")["id"])).code == "RESTAURANT_CLOSED"
    pune = find("Pune")["id"]
    assert (await cart.add(user, pune)).code == "OUT_OF_CITY"
    monkeypatch.setattr(config, "STRICT_CITY", False)
    assert (await cart.add(user, pune)).ok


async def test_most_specific_refusal_wins():
    # D0001 is in Bengaluru and not Jain. A Jain user in Mumbai hears about the diet first.
    assert (await cart.add(await make_user("jain", city="Mumbai"), "D0001")).code == "DIET_BLOCKED"
    closed = find(is_open=False, restaurant="R013")["id"]
    assert (await cart.add(await make_user(city="Mumbai"), closed)).code == "RESTAURANT_CLOSED"


async def test_make_it_two_sets_two_not_three():
    user = await make_user()
    await cart.add(user, "D0001")
    r = await cart.add(user, "D0001", 2, mode="set")
    assert [i.quantity for i in r.items] == [2] and r.total == 2 * 343
    assert [i.quantity for i in (await cart.add(user, "D0001")).items] == [3]


async def test_remove_dish_even_if_it_became_unsafe():
    user = await make_user()
    await cart.add(user, "D0001")
    await set_profile(user, diet="jain")
    assert (await cart.add(user, "D0001", 3, mode="set")).code == "DIET_BLOCKED"
    r = await cart.add(user, "D0001", 0, mode="set")
    assert r.ok and r.items == []


async def test_second_restaurant_needs_replace_cart():
    user = await make_user()
    other = find(where=lambda d: d["restaurant_id"] != "R001")
    await cart.add(user, "D0001")
    assert (await cart.add(user, other["id"])).code == "RESTAURANT_CONFLICT"
    assert [i.dish_id for i in (await cart.view(user)).items] == ["D0001"]
    r = await cart.add(user, other["id"], replace_cart=True)
    assert [i.dish_id for i in r.items] == [other["id"]]


async def test_refused_replacement_keeps_the_cart():
    user = await make_user("veg")
    await cart.add(user, "D0001")
    meat = find(where=lambda d: d["veg_type"] == "nonveg" and d["restaurant_id"] != "R001")
    assert (await cart.add(user, meat["id"], replace_cart=True)).code == "DIET_BLOCKED"
    assert len((await cart.view(user)).items) == 1


@pytest.mark.parametrize("quantity, mode", [(0, "add"), (-1, "set"), (51, "set"), (1, "delete")])
async def test_bad_input(quantity, mode):
    assert (await cart.add(await make_user(), "D0001", quantity, mode)).code == "INVALID_INPUT"


async def test_adding_past_fifty_and_unknown_dish():
    user = await make_user()
    await cart.add(user, "D0001", 50)
    assert (await cart.add(user, "D0001")).code == "INVALID_INPUT"
    assert (await cart.add(user, "D9999")).code == "NOT_FOUND"


async def test_simultaneous_first_adds_share_one_cart():
    user = await make_user()
    results = await asyncio.gather(*(cart.add(user, "D0001") for _ in range(5)))
    assert all(r.ok for r in results) and await count("carts") == 1
    assert (await cart.view(user)).items[0].quantity == 5


async def test_carts_are_private_and_eta_uses_slowest_dish():
    a, b = await make_user(), await make_user()
    dishes = [d for d in find(restaurant="R001", n=25)]
    for d in dishes[:4]:
        await cart.add(a, d["id"])
    view = await cart.view(a)
    slowest = max(d["prep_minutes"] for d in dishes[:4])
    single = await cart.add(b, dishes[0]["id"])
    travel = single.eta_minutes - dishes[0]["prep_minutes"]
    assert view.eta_minutes == slowest + travel
    assert [i.dish_id for i in (await cart.view(b)).items] == [dishes[0]["id"]]
    assert RESTAURANTS["R001"]["name"] == view.restaurant_name


async def test_limits_said_in_chat_are_checked_when_adding():
    user = await make_user()
    paneer = find(where=named("Paneer Butter Masala"))
    r = await cart.add(user, paneer["id"], exclude_allergens=["vegan"])
    assert r.code == "ALLERGEN_BLOCKED" and not r.items
    meat = find(where=lambda d: d["veg_type"] == "nonveg")
    assert (await cart.add(user, meat["id"], exclude_allergens=["eggetarian"])).code == "DIET_BLOCKED"
    assert (await cart.add(user, meat["id"], veg_only=True)).code == "DIET_BLOCKED"
