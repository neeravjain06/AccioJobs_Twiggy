"""Finding dishes (PRD 13). Suggestions for empty results arrive in Phase 3."""
from collections.abc import Sequence

from sqlalchemy import select

from app.db.models import Dish, Profile, Restaurant
from app.db.session import Session
from app.services.geo import travel_minutes
from app.services.results import DishMatch, MenuDish, MenuResult, RestaurantMatch, SearchResult
from app.services.safety import Limits, blocked, refusal

DISHES_PER_RESTAURANT = 3
SORTS = {
    "rating": lambda r: -r.rating,
    "price": lambda r: min(d.price for d in r.dishes),
    "eta": lambda r: min(d.eta_minutes for d in r.dishes),
}


def _dish_fields(dish: Dish, travel: int) -> dict:
    return dict(dish_id=dish.id, name=dish.name, price=dish.price, spice_level=dish.spice_level,
                rating=dish.rating, eta_minutes=dish.prep_minutes + travel)


async def search(
    user_id: int, query: str = "", cuisine: str = "", veg_only: bool = False,
    max_price: int | None = None, min_rating: float | None = None,
    max_eta_minutes: int | None = None, min_spice: int | None = None, max_spice: int | None = None,
    exclude_allergens: Sequence[str] = (), sort_by: str = "rating", limit: int = 5,
) -> SearchResult:
    problem = None
    if sort_by not in SORTS:
        problem = f"sort_by must be one of {', '.join(SORTS)}."
    elif not 1 <= limit <= 20:
        problem = "limit must be from 1 to 20."
    elif any(v is not None and not 0 <= v <= 5 for v in (min_spice, max_spice, min_rating)):
        problem = "Spice and rating must be from 0 to 5."
    elif any(v is not None and v < 0 for v in (max_price, max_eta_minutes)):
        problem = "Price and delivery time can't be negative."
    if problem:
        return SearchResult(ok=False, code="INVALID_INPUT", message=problem)

    words = query.lower().split()
    async with Session() as s:
        profile = await s.get_one(Profile, user_id)
        rows = select(Restaurant, Dish).join(Dish).where(
            Restaurant.city == profile.city, Restaurant.is_open).order_by(Dish.id)
        if cuisine:
            rows = rows.where(Restaurant.cuisine.icontains(cuisine.strip(), autoescape=True))
        if min_rating is not None:
            rows = rows.where(Restaurant.rating >= min_rating)
        if max_price is not None:
            rows = rows.where(Dish.price <= max_price)
        if min_spice is not None:
            rows = rows.where(Dish.spice_level >= min_spice)
        if max_spice is not None:
            rows = rows.where(Dish.spice_level <= max_spice)
        for word in words:
            rows = rows.where((Dish.name + " " + Restaurant.cuisine).icontains(word, autoescape=True))
        found = (await s.execute(rows)).all()

    limits = Limits.of(profile, exclude_allergens, veg_only)
    matches: dict[str, RestaurantMatch] = {}
    hidden = 0
    for restaurant, dish in found:
        travel = travel_minutes(profile, restaurant)
        if max_eta_minutes is not None and dish.prep_minutes + travel > max_eta_minutes:
            continue
        if blocked(dish, limits):
            hidden += 1
            continue
        match = matches.setdefault(restaurant.id, RestaurantMatch(
            restaurant_id=restaurant.id, name=restaurant.name, cuisine=restaurant.cuisine,
            rating=restaurant.rating, dishes=[]))
        match.dishes.append(DishMatch(**_dish_fields(dish, travel)))

    order = {"rating": lambda d: -d.rating, "price": lambda d: d.price, "eta": lambda d: d.eta_minutes}
    for match in matches.values():
        match.dishes = sorted(match.dishes, key=order[sort_by])[:DISHES_PER_RESTAURANT]
    top = sorted(matches.values(), key=SORTS[sort_by])[:limit]
    message = f"{len(matches)} open restaurants match." if matches else "Nothing matches."
    if hidden:
        message += f" {hidden} matching dishes are hidden because they break the diet or allergy limits."
    return SearchResult(message=message, restaurants=top, hidden_for_safety=hidden)


async def menu(user_id: int, restaurant_id: str) -> MenuResult:
    async with Session() as s:
        profile = await s.get_one(Profile, user_id)
        restaurant = await s.get(Restaurant, restaurant_id)
        if restaurant is None:
            return MenuResult(ok=False, code="NOT_FOUND", message="No restaurant has that ID.")
        dishes = (await s.scalars(
            select(Dish).where(Dish.restaurant_id == restaurant_id).order_by(Dish.id))).all()

    limits, travel = Limits.of(profile), travel_minutes(profile, restaurant)
    rows = []
    for dish in dishes:
        reason = refusal(dish, restaurant, profile, limits)
        rows.append(MenuDish(
            **_dish_fields(dish, travel), veg_type=dish.veg_type, jain_friendly=dish.jain_friendly,
            allergens=dish.allergens, allowed=reason is None, blocked_reason=reason and reason[1]))
    return MenuResult(restaurant_id=restaurant.id, restaurant_name=restaurant.name,
                      is_open=restaurant.is_open, dishes=rows,
                      message=f"{sum(r.allowed for r in rows)} of {len(rows)} dishes can be ordered.")
