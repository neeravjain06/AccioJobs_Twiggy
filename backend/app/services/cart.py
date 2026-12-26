"""One active cart per user, holding dishes from one restaurant."""
from collections.abc import Sequence

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert

from app.db.models import Cart, CartItem, Dish, Profile, Restaurant
from app.db.session import Session
from app.services.geo import travel_minutes
from app.services.party import Party, load_party
from app.services.results import CartLine, CartResult
from app.services.safety import refusal

MAX_QUANTITY = 50


async def lock_active(s, user_id: int) -> Cart:
    """The user's active cart, locked until the transaction ends. Creates one if needed."""
    while True:
        await s.execute(insert(Cart).values(user_id=user_id).on_conflict_do_nothing(
            index_elements=["user_id"], index_where=text("status = 'active'")))
        cart = await s.scalar(
            select(Cart).where(Cart.user_id == user_id, Cart.status == "active").with_for_update())
        if cart:  # None if the cart was ordered while we waited for its lock
            return cart


async def lines(s, cart_id: int) -> list[tuple[CartItem, Dish]]:
    rows = await s.execute(select(CartItem, Dish).join(Dish).where(CartItem.cart_id == cart_id)
                           .order_by(CartItem.id))
    return [tuple(r) for r in rows]


def contents(party: Party, restaurant, rows) -> dict:
    """The fields shared by cart and preview results."""
    members = {"members": party.shown()} if party.members else {}
    if not rows:
        return members
    return members | dict(
        restaurant_id=restaurant.id, restaurant_name=restaurant.name,
        items=[CartLine(dish_id=d.id, name=d.name, quantity=i.quantity, price=d.price,
                        line_total=d.price * i.quantity, member_id=i.member_id,
                        member_name=party.name(i.member_id)) for i, d in rows],
        total=sum(d.price * i.quantity for i, d in rows),
        eta_minutes=max(d.prep_minutes for _, d in rows) + travel_minutes(party.profile, restaurant),
    )


async def _show(s, cart: Cart | None, profile, message: str = "", **refused) -> CartResult:
    rows = await lines(s, cart.id) if cart else []
    restaurant = await s.get(Restaurant, rows[0][1].restaurant_id) if rows else None
    party = await load_party(s, profile, cart.group_id if cart else None)
    return CartResult(message=message or ("" if rows else "The cart is empty."),
                      **contents(party, restaurant, rows), **refused)


async def view(user_id: int) -> CartResult:
    async with Session() as s:
        cart = await s.scalar(select(Cart).where(Cart.user_id == user_id, Cart.status == "active"))
        return await _show(s, cart, await s.get_one(Profile, user_id))


async def add(user_id: int, dish_id: str, quantity: int = 1, mode: str = "add",
              replace_cart: bool = False, member_id: int | None = None,
              exclude_allergens: Sequence[str] = (), veg_only: bool = False) -> CartResult:
    """mode="add" increases the quantity, mode="set" makes it exact, and set to 0 removes the dish.

    In a group order, member_id says whose dish it is. Without it the dish is shared.
    exclude_allergens and veg_only are limits the user stated for this order, on top of the profile's.
    """
    if mode not in ("add", "set") or not (0 if mode == "set" else 1) <= quantity <= MAX_QUANTITY:
        return CartResult(ok=False, code="INVALID_INPUT", message=(
            f'mode must be "add" (quantity 1 to {MAX_QUANTITY}) or "set" (quantity 0 to {MAX_QUANTITY}).'))

    async with Session.begin() as s:
        profile = await s.get_one(Profile, user_id)
        cart = await lock_active(s, user_id)

        async def refuse(code: str, message: str) -> CartResult:
            return await _show(s, cart, profile, message, ok=False, code=code)

        party = await load_party(s, profile, cart.group_id, exclude_allergens, veg_only)
        if member_id is not None and party.name(member_id) is None:
            return await refuse("NOT_FOUND", "No one in this order has that member_id. Leave it out if this "
                                             "isn't a group order.")
        dish = await s.get(Dish, dish_id)
        if dish is None:
            return await refuse("NOT_FOUND", "No dish has that ID.")
        item = await s.scalar(
            select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish_id,
                                   CartItem.member_id.is_not_distinct_from(member_id)))

        if quantity == 0:  # removing is always allowed, even if the dish is now unsafe
            if item:
                await s.delete(item)
                await s.flush()
            if not await lines(s, cart.id):
                cart.restaurant_id = None
            return await _show(s, cart, profile, f"{dish.name} is not in the cart now.")

        restaurant = await s.get_one(Restaurant, dish.restaurant_id)
        if reason := refusal(dish, restaurant, profile, party.limits(member_id)):
            return await refuse(*reason)
        if cart.restaurant_id not in (None, restaurant.id):
            if not replace_cart:
                return await refuse("RESTAURANT_CONFLICT", (
                    "The cart has dishes from another restaurant. Ask the user, then use "
                    "replace_cart=true to empty it first."))
            await s.execute(delete(CartItem).where(CartItem.cart_id == cart.id))

        new = quantity + (item.quantity if item and mode == "add" else 0)
        if new > MAX_QUANTITY:
            return await refuse("INVALID_INPUT", f"A dish is limited to {MAX_QUANTITY} per cart.")
        if item:
            item.quantity = new
        else:
            s.add(CartItem(cart_id=cart.id, dish_id=dish_id, quantity=new, member_id=member_id))
        cart.restaurant_id = restaurant.id
        await s.flush()
        return await _show(s, cart, profile, f"The cart has {new} x {dish.name}.")
