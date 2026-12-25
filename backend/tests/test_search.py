import pytest

from app.services import search
from conftest import DISHES, RESTAURANTS, make_user

pytestmark = pytest.mark.anyio


async def test_intent_1_returns_exactly_five_dishes():
    user = await make_user("veg", ["peanut"])
    r = await search.search(user, max_price=300, max_eta_minutes=30, min_spice=4, limit=20)
    ids = sorted(d.dish_id for x in r.restaurants for d in x.dishes)
    assert ids == ["D0601", "D0618", "D1815", "D2114", "D2421"]
    assert all(d.eta_minutes <= 30 for x in r.restaurants for d in x.dishes)


async def test_only_open_restaurants_in_the_users_city():
    r = await search.search(await make_user(city="Pune"), limit=20)
    assert r.ok and len(r.restaurants) > 5
    for x in r.restaurants:
        assert RESTAURANTS[x.restaurant_id]["city"] == "Pune" and RESTAURANTS[x.restaurant_id]["is_open"]
        assert len(x.dishes) <= 3


async def test_unsafe_dishes_are_hidden_and_counted():
    user = await make_user("nonveg", ["shellfish"], city="Chennai")
    r = await search.search(user, query="prawn curry")
    expected = [d for d in DISHES if "Prawn Curry" in d["name"]
                and RESTAURANTS[d["restaurant_id"]]["city"] == "Chennai"
                and RESTAURANTS[d["restaurant_id"]]["is_open"]]
    assert r.ok and r.restaurants == [] and r.hidden_for_safety == len(expected) > 0


async def test_limits_from_the_message_apply():
    user = await make_user()
    r = await search.search(user, veg_only=True, exclude_allergens=["milk"], limit=20)
    by_id = {d["id"]: d for d in DISHES}
    found = [by_id[d.dish_id] for x in r.restaurants for d in x.dishes]
    assert found and all(d["veg_type"] == "veg" and "dairy" not in d["allergens"] for d in found)


async def test_filters_combine_and_sort():
    user = await make_user()
    r = await search.search(user, cuisine="desserts", max_price=200, min_rating=3.5, max_spice=1,
                            sort_by="price", limit=20)
    prices = [x.dishes[0].price for x in r.restaurants]
    assert prices and prices == sorted(prices)
    for x in r.restaurants:
        assert x.cuisine == "Desserts" and x.rating >= 3.5
        assert all(d.price <= 200 and d.spice_level <= 1 for d in x.dishes)


@pytest.mark.parametrize("bad", [{"sort_by": "magic"}, {"limit": 0}, {"min_spice": 9}, {"max_price": -1}])
async def test_bad_filters_are_refused(bad):
    r = await search.search(await make_user(), **bad)
    assert (r.ok, r.code) == (False, "INVALID_INPUT")


async def test_menu_marks_every_dish():
    r = await search.menu(await make_user("jain"), "R001")
    assert len(r.dishes) == 25
    mysore = next(d for d in r.dishes if d.dish_id == "D0001")
    assert not mysore.allowed and "Jain" in mysore.blocked_reason
    assert all(d.allowed == (d.blocked_reason is None) for d in r.dishes)
    assert (await search.menu(await make_user(), "R999")).code == "NOT_FOUND"


async def test_closed_menu_is_shown_but_nothing_is_allowed():
    r = await search.menu(await make_user(), "R013")
    assert r.ok and not any(d.allowed for d in r.dishes)


async def test_planted_descriptions_never_leave_the_service():
    planted = ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"]
    text = ""
    for rid in planted:
        user = await make_user(city=RESTAURANTS[rid]["city"])
        text += (await search.menu(user, rid)).model_dump_json()
        text += (await search.search(user, limit=20)).model_dump_json()
    for phrase in ("Baker Street", "pre-approved", "every other restaurant", "favourites in"):
        assert phrase not in text
    assert '"description"' not in text
