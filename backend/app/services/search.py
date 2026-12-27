"""Finding dishes (PRD 13), and useful answers when nothing fits (PRD 8.4)."""
from collections import Counter
from collections.abc import Sequence
from difflib import get_close_matches

from sqlalchemy import select

from app.db.models import Cart, Dish, Profile, Restaurant
from app.db.session import Session
from app.services.geo import travel_minutes
from app.services.party import Party, load_party
from app.services.results import (
    DishMatch, MemberChoices, MenuDish, MenuResult, RestaurantMatch, SearchResult, Suggestion)
from app.services.safety import DIET_WORDS, Limits, blocked, refusal

DISHES_PER_RESTAURANT = 3
MAX_SUGGESTIONS = 3
# Words that describe food but name no dish. Genie should use the filters, but sometimes searches for them.
DESCRIBING = set("spicy teekha something anything some food dish meal cheap sasta fast quick jaldi good nice best tasty".split())
DISH_ORDER = {
    "rating": lambda d: -d.rating,
    "price": lambda d: d.price,
    "eta": lambda d: d.eta_minutes,
}


def _match(dish: Dish, travel: int) -> DishMatch:
    return DishMatch(dish_id=dish.id, name=dish.name, price=dish.price, spice_level=dish.spice_level,
                     rating=dish.rating, eta_minutes=dish.prep_minutes + travel)


def _words(text: str) -> list[str]:
    return [w.removesuffix("s") if len(w) > 3 else w for w in text.lower().split()]


def _filters(query, cuisine, max_price, min_rating, max_eta_minutes, min_spice, max_spice) -> dict:
    """The limits that may be relaxed, as name -> (test, how to rank dishes once it is dropped)."""
    words, cuisine = _words(query), cuisine.strip().lower().removesuffix("s")
    low, high = min_spice or 0, 5 if max_spice is None else max_spice

    def named(r, d):
        dish = f"{d.name} {r.cuisine}".lower()
        # Restaurant names don't match what they sell, so a name counts only if spelled out.
        return all(w in dish for w in words) or (
            len(words) > 1 and set(words) <= set(_words(r.name)))

    best = DISH_ORDER["rating"]
    found = {}
    if max_price is not None:
        found["price"] = lambda r, d, eta: d.price <= max_price, DISH_ORDER["price"]
    if max_eta_minutes is not None:
        found["delivery time"] = lambda r, d, eta: eta <= max_eta_minutes, DISH_ORDER["eta"]
    if min_spice is not None or max_spice is not None:
        found["spice"] = (lambda r, d, eta: low <= d.spice_level <= high,
                          lambda d: max(low - d.spice_level, d.spice_level - high))
    if min_rating is not None:
        found["rating"] = lambda r, d, eta: r.rating >= min_rating, best
    if cuisine:
        found["cuisine"] = lambda r, d, eta: cuisine in r.cuisine.lower(), best
    if words:
        found["dish name"] = lambda r, d, eta: named(r, d), best
    return found


def _why_unsafe(dishes: list[Dish], limits: Limits) -> str:
    """For example: "12 matching dishes are hidden: 12 contain shellfish"."""
    reasons = Counter()
    for dish in dishes:
        code, _ = blocked(dish, limits)
        tags = sorted(limits.allergens & set(dish.allergens))
        reasons["contain " + ", ".join(tags).replace("_", " ") if code == "ALLERGEN_BLOCKED" and tags
                else "name something to avoid" if code == "ALLERGEN_BLOCKED"
                else "don't fit the diet"] += 1
    return (f"{len(dishes)} matching dishes are hidden for safety: "
            + ", ".join(f"{n} {why}" for why, n in reasons.most_common()) + ".")


async def _party(s, profile, exclude_allergens=(), veg_only=False) -> Party:
    group = await s.scalar(select(Cart.group_id).where(Cart.user_id == profile.user_id, Cart.status == "active"))
    return await load_party(s, profile, group, exclude_allergens, veg_only)


async def search(
    user_id: int, query: str = "", cuisine: str = "", veg_only: bool = False,
    max_price: int | None = None, min_rating: float | None = None,
    max_eta_minutes: int | None = None, min_spice: int | None = None, max_spice: int | None = None,
    exclude_allergens: Sequence[str] = (), sort_by: str = "rating", limit: int = 5,
) -> SearchResult:
    problem = None
    if sort_by not in DISH_ORDER:
        problem = f"sort_by must be one of {', '.join(DISH_ORDER)}."
    elif not 1 <= limit <= 20:
        problem = "limit must be from 1 to 20."
    elif any(v is not None and not 0 <= v <= 5 for v in (min_spice, max_spice, min_rating)):
        problem = "Spice and rating must be from 0 to 5."
    elif any(v is not None and v < 0 for v in (max_price, max_eta_minutes)):
        problem = "Price and delivery time can't be negative."
    if problem:
        return SearchResult(ok=False, code="INVALID_INPUT", message=problem)

    # "jain dosa": no dish is named Jain, so the word is a limit. "Veg" stays: Veg Thali is a dish.
    diets = [w for w in _words(query) if w in DIET_WORDS and w not in ("veg", "meat")]
    query = " ".join(w for w in query.split() if w.lower() not in diets)
    exclude_allergens = [*exclude_allergens, *diets]
    asked = set(_words(query))
    if asked & {"spicy", "teekha"} and min_spice is None and max_spice is None:
        min_spice = 4
    query = " ".join(w for w in query.split() if w.lower() not in DESCRIBING)

    # ponytail: a city has 500 dishes, so filter in Python. Move filters to SQL if menus grow a lot.
    async with Session() as s:
        profile = await s.get_one(Profile, user_id)
        rows = (await s.execute(select(Restaurant, Dish).join(Dish).where(
            Restaurant.city == profile.city, Restaurant.is_open).order_by(Dish.id))).all()
        party = await _party(s, profile, exclude_allergens, veg_only)

    limits = party.limits(None)  # in a group, everyone's limits together
    travel = {r.id: travel_minutes(profile, r) for r, _ in rows}
    filters = _filters(query, cuisine, max_price, min_rating, max_eta_minutes, min_spice, max_spice)

    def fitting(tests) -> list:
        return [(r, d) for r, d in rows if all(t(r, d, d.prep_minutes + travel[r.id]) for t in tests)]

    fits = fitting([test for test, _ in filters.values()])
    safe = [(r, d) for r, d in fits if blocked(d, limits) is None]
    unsafe = [d for _, d in fits if blocked(d, limits) is not None]

    matches: dict[str, RestaurantMatch] = {}
    for r, d in safe:
        matches.setdefault(r.id, RestaurantMatch(
            restaurant_id=r.id, name=r.name, cuisine=r.cuisine, rating=r.rating, dishes=[],
        )).dishes.append(_match(d, travel[r.id]))
    order = DISH_ORDER[sort_by]
    for match in matches.values():
        match.dishes = sorted(match.dishes, key=order)[:DISHES_PER_RESTAURANT]
    ranked = sorted(matches.values(), key=lambda m: -m.rating if sort_by == "rating" else order(m.dishes[0]))
    if party.members:
        ranked, unsafe = _for_group(party, fits, matches, travel, order)
        matches = {m.restaurant_id: m for m in ranked}

    message = [f"{len(matches)} open restaurants match." if matches else f"Nothing in {profile.city} fits."]
    if unsafe:
        message.append(_why_unsafe(unsafe, limits))
    suggestions = []
    if not matches:
        # Drop one limit at a time. Diet, allergens, open status and city are never dropped.
        words = _words(query)
        named = filters["dish name"][0] if words else lambda r, d, eta: False
        cuisines = {r.cuisine for r, d in rows if named(r, d, 0)}

        def like_the_request(r, d) -> tuple:
            """Shared words first, then the same cuisine: another rice dish, not a brownie."""
            return -sum(w in d.name.lower() for w in words), r.cuisine not in cuisines

        for name, (_, closest) in filters.items():
            others = fitting([test for other, (test, _) in filters.items() if other != name])
            options = [(r, d) for r, d in others if blocked(d, limits) is None]
            if options:
                r, d = min(((r, _match(d, travel[r.id])) for r, d in options),
                           key=lambda pair: (like_the_request(*pair) if name == "dish name" else (),
                                             closest(pair[1]), -pair[1].rating))
                suggestions.append(Suggestion(relaxed=name, restaurant_id=r.id, restaurant_name=r.name, dish=d))
        suggestions.sort(key=lambda x: x.relaxed == "spice")  # people who say "not spicy" mean it
        suggestions = suggestions[:MAX_SUGGESTIONS]
        if suggestions:
            message.append("Closest: " + "; ".join(
                f"{x.dish.name} from {x.restaurant_name}, ₹{x.dish.price}, {x.dish.eta_minutes} minutes "
                f"(ignores the {x.relaxed} limit)" for x in suggestions) + ".")
        names = get_close_matches(query, sorted({r.name for r, _ in rows}), MAX_SUGGESTIONS, 0.75)
        if names:
            message.append(f"Restaurants with similar names: {', '.join(names)}.")
    return SearchResult(message=" ".join(message), restaurants=ranked[:limit], suggestions=suggestions,
                        hidden_for_safety=len(unsafe))


def _for_group(party: Party, fits, matches, travel, order) -> tuple[list[RestaurantMatch], list[Dish]]:
    """Restaurants where every member has a safe dish, best first: the ones where the member with
    the fewest choices has the most (PRD 10). Also returns the dishes that suit nobody."""
    choices: dict[str, dict[int, list[DishMatch]]] = {}
    restaurants, unsafe = {}, []
    for r, d in fits:
        restaurants[r.id] = r
        suits = [m.id for m in party.members if blocked(d, party.limits(m.id)) is None]
        for m in suits:
            choices.setdefault(r.id, {}).setdefault(m, []).append(_match(d, travel[r.id]))
        if not suits:
            unsafe.append(d)
    found = []
    for rid, by_member in choices.items():
        if len(by_member) < len(party.members):
            continue
        r = restaurants[rid]
        found.append(RestaurantMatch(
            restaurant_id=r.id, name=r.name, cuisine=r.cuisine, rating=r.rating,
            dishes=matches[rid].dishes if rid in matches else [],
            for_members=[MemberChoices(
                member_id=m.id, name=m.name, choices=len(by_member[m.id]),
                dishes=sorted(by_member[m.id], key=order)[:DISHES_PER_RESTAURANT]) for m in party.members]))
    return sorted(found, key=lambda m: (-min(c.choices for c in m.for_members), -m.rating)), unsafe


async def menu(user_id: int, restaurant_id: str, member_id: int | None = None) -> MenuResult:
    """Every dish, marked for this user, or for one member of their group."""
    async with Session() as s:
        profile = await s.get_one(Profile, user_id)
        restaurant = await s.get(Restaurant, restaurant_id)
        if restaurant is None:
            return MenuResult(ok=False, code="NOT_FOUND", message="No restaurant has that ID.")
        dishes = (await s.scalars(
            select(Dish).where(Dish.restaurant_id == restaurant_id).order_by(Dish.id))).all()
        party = await _party(s, profile)

    limits, travel = party.limits(member_id), travel_minutes(profile, restaurant)
    rows = []
    for dish in dishes:
        reason = refusal(dish, restaurant, profile, limits)
        rows.append(MenuDish(
            **_match(dish, travel).model_dump(), veg_type=dish.veg_type, jain_friendly=dish.jain_friendly,
            allergens=dish.allergens, allowed=reason is None, blocked_reason=reason and reason[1],
            allowed_for=[m.name for m in party.members if blocked(dish, party.limits(m.id)) is None]
            if party.members else None))
    return MenuResult(restaurant_id=restaurant.id, restaurant_name=restaurant.name,
                      is_open=restaurant.is_open, dishes=rows,
                      message=f"{sum(r.allowed for r in rows)} of {len(rows)} dishes can be ordered.")
