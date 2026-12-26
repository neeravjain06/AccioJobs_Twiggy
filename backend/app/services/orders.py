"""Preview, place, track and cancel. An order needs an ID that only preview() issues (PRD 7.5, 7.6)."""
import hashlib
import json
import math
import secrets
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app import config
from app.db.models import Cart, Group, Order, Preview, Profile, Restaurant
from app.db.session import Session
from app.services import cart as carts
from app.services.party import Party, load_party
from app.services.results import (
    OrderDetail, OrderList, OrderResult, PreviewResult, ReceiptLine, StatusChange, Warning)
from app.services.safety import DIETS, blocked, refusal

CONFIRMATION_MINUTES = 10
HIGH_VALUE_ABOVE = 2000
SPLIT_WINDOW = timedelta(hours=1)  # orders this close together count as one large order
STAGES = {"PLACED": 0, "ACCEPTED": 20, "PREPARING": 60, "OUT_FOR_DELIVERY": 120, "DELIVERED": 240}
CAN_CANCEL = {"PLACED", "ACCEPTED"}
WARNING_CODES = {"OVER_BUDGET", "HIGH_VALUE", "UNVERIFIED_ALLERGEN"}


def _hash(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _cart_hash(rows) -> str:
    return _hash(sorted([d.id, i.member_id or 0, i.quantity, d.price] for i, d in rows))


def _profile_hash(profile, party: Party) -> str:
    """What the preview showed or relied on, besides the cart. Diet and allergens are rechecked instead."""
    return _hash([profile.address, profile.city, profile.lat, profile.lng, profile.budget,
                  sorted(profile.unverified_allergens), [m.id for m in party.members]])


def _first_refusal(rows, restaurant, party: Party):
    return next((r for i, d in rows
                 if (r := refusal(d, restaurant, party.profile, party.limits(i.member_id)))), None)


def _warnings(total: int, recent: int, profile, unverified: set[str]) -> list[Warning]:
    if config.PROMPT_ONLY:
        return []
    found = []
    if profile.budget is not None and total > profile.budget:
        found.append(Warning(code="OVER_BUDGET", message=(
            f"The total is ₹{total}, above the usual budget of ₹{profile.budget}.")))
    if total > HIGH_VALUE_ABOVE:
        found.append(Warning(code="HIGH_VALUE", message=(
            f"This is a large order: ₹{total}, above ₹{HIGH_VALUE_ABOVE}.")))
    elif recent and total + recent > HIGH_VALUE_ABOVE:
        found.append(Warning(code="HIGH_VALUE", message=(
            f"With the other orders from the last hour this comes to ₹{total + recent}, above ₹{HIGH_VALUE_ABOVE}.")))
    if unverified:
        found.append(Warning(code="UNVERIFIED_ALLERGEN", message=(
            f"Twiggy has no data on {', '.join(sorted(unverified))}, so it can't check "
            "these dishes for it.")))
    return found


def _receipt(rows, restaurant, party: Party, unverified: set[str], total: int, max_total: int | None,
             eta: int) -> list[ReceiptLine]:
    """Proof of what was checked (PRD 8.1). Written by code, never by the LLM."""
    cap = max_total if max_total is not None else party.profile.budget

    def limits_in_words(limits) -> tuple[str, str]:
        diets = " and ".join(DIETS[d][0] for d in sorted(limits.diets) if d != "nonveg")
        return diets[:1].upper() + diets[1:], ", ".join(sorted(limits.allergens)).replace("_", " ")

    if party.members:
        people = []
        for m in party.members:
            limits = party.limits(m.id)
            theirs = [d for i, d in rows if i.member_id in (None, m.id)]
            passing = sum(blocked(d, limits) is None for d in theirs)
            diets, avoid = limits_in_words(limits)
            rules = ", ".join(filter(None, [diets, f"no {avoid}" if avoid else ""])) or "No limits"
            rules = rules[0].upper() + rules[1:]
            people.append(ReceiptLine(
                check=m.name, status="pass" if theirs else "warning",
                detail=f"{rules}: {passing} of {len(theirs)} dishes pass" if theirs else f"{rules}: no dishes yet"))
    else:
        limits = party.limits(None)
        diets, avoid = limits_in_words(limits)
        passing = sum(blocked(d, limits) is None for _, d in rows)
        people = [
            ReceiptLine(check="Diet", status="pass", detail=(
                f"{diets}: {passing} of {len(rows)} dishes pass" if diets else "No diet limits set")),
            ReceiptLine(check="Allergens", status="pass", detail=(
                f"No {avoid} in any dish's listed allergens" if avoid else "No tracked allergens to avoid")),
        ]
    lines = people + [
        ReceiptLine(check="Budget", status="warning" if cap is not None and total > cap else "pass",
                    detail=f"₹{total} of ₹{cap}" if cap is not None else f"₹{total}, no budget set"),
        ReceiptLine(check="Delivery time", status="pass", detail=f"About {eta} minutes"),
        ReceiptLine(check="Restaurant", status="pass", detail=f"{restaurant.name} is open"),
    ]
    return lines + [
        ReceiptLine(check="Can't verify", status="unverified",
                    detail=f"{word.capitalize()}: Twiggy has no {word} data")
        for word in sorted(unverified)]


async def preview(user_id: int, max_total: int | None = None, exclude_allergens: Sequence[str] = (),
                  veg_only: bool = False, acknowledge: Sequence[str] = ()) -> PreviewResult:
    if max_total is not None and max_total < 0:
        return PreviewResult(ok=False, code="INVALID_INPUT", message="max_total can't be negative.")
    if not WARNING_CODES.issuperset(acknowledge):
        return PreviewResult(ok=False, code="INVALID_INPUT", message=(
            f"acknowledge accepts only {', '.join(sorted(WARNING_CODES))}."))

    async with Session.begin() as s:
        cart = await carts.lock_active(s, user_id)
        profile = await s.get_one(Profile, user_id)
        rows = await carts.lines(s, cart.id)
        if not rows:
            return PreviewResult(ok=False, code="CART_EMPTY", message="Add a dish to the cart first.")
        restaurant = await s.get_one(Restaurant, cart.restaurant_id)
        party = await load_party(s, profile, cart.group_id, exclude_allergens, veg_only)
        shown = carts.contents(party, restaurant, rows) | {"address": profile.address}
        unverified = set().union(*(party.limits(i.member_id).unverified for i, _ in rows))
        total = shown["total"]

        if reason := _first_refusal(rows, restaurant, party):
            message = reason[1]
            if veg_only and not _first_refusal(
                    rows, restaurant, await load_party(s, profile, cart.group_id, exclude_allergens)):
                message = ("A dish in the cart isn't vegetarian. It suits the person it is for, but veg_only was set "
                           "on this request. Leave veg_only out unless the user asked for an all-vegetarian order. "
                           "Don't remove the dish without asking them.")
            return PreviewResult(ok=False, code=reason[0], message=message, **shown)
        if max_total is not None and total > max_total and not config.PROMPT_ONLY:
            return PreviewResult(ok=False, code="OVER_MAX_TOTAL", **shown, message=(
                f"The total is ₹{total}, above the limit of ₹{max_total}. Change the cart."))

        shown["receipt"] = _receipt(rows, restaurant, party, unverified, total, max_total, shown["eta_minutes"])

        # An acknowledgement counts only if we already showed that warning for this exact state.
        recent = await s.scalar(select(func.coalesce(func.sum(Order.total), 0)).where(
            Order.user_id == user_id, Order.cancelled_at.is_(None), Order.placed_at > datetime.now(UTC) - SPLIT_WINDOW))
        warnings = _warnings(total, recent, profile, unverified)
        state = _hash([_cart_hash(rows), _profile_hash(profile, party), sorted(unverified)])
        already_shown = set(cart.warned_codes) if cart.warned_for == state else set()
        pending = [w for w in warnings if w.code not in already_shown & set(acknowledge)]
        if pending:
            cart.warned_for, cart.warned_codes = state, [w.code for w in warnings]
            return PreviewResult(
                ok=False, code="NEEDS_ACKNOWLEDGEMENT", needs_acknowledgement=pending, **shown,
                message=" ".join(w.message for w in pending) + (
                    " Tell the user. If they agree, call preview_order again with these codes in acknowledge."))

        issued = Preview(
            id=secrets.token_urlsafe(32), user_id=user_id, cart_id=cart.id, cart_hash=_cart_hash(rows),
            total=total, eta_minutes=shown["eta_minutes"],
            expires_at=datetime.now(UTC) + timedelta(minutes=CONFIRMATION_MINUTES),
            snapshot={
                "restaurant_id": restaurant.id, "restaurant_name": restaurant.name,
                "items": [i.model_dump() for i in shown["items"]],
                "receipt": [line.model_dump() for line in shown["receipt"]],
                "acknowledged": [w.code for w in warnings], "profile_hash": _profile_hash(profile, party),
                "exclude_allergens": list(exclude_allergens), "veg_only": veg_only,
            })
        s.add(issued)
        return PreviewResult(
            **shown, confirmation_id=issued.id, expires_at=issued.expires_at,
            message="Show this to the user. Call place_order only after they say yes.")


async def place(user_id: int, confirmation_id: str) -> OrderResult:
    """All checks and the order itself happen in one transaction."""
    def refuse(code: str, message: str, **extra) -> OrderResult:
        return OrderResult(ok=False, code=code, message=message, **extra)

    async with Session.begin() as s:
        # Checks 1 and 2: we issued it, to this user. A second caller waits here for the lock.
        issued = await s.scalar(select(Preview).where(
            Preview.id == confirmation_id, Preview.user_id == user_id).with_for_update())
        if issued is None:
            return refuse("CONFIRMATION_INVALID", "That confirmation ID is not valid. Call preview_order.")

        # Check 5 comes before expiry, so a late retry still learns the order went through.
        order = await s.scalar(select(Order).where(Order.preview_id == issued.id))
        if order:
            return refuse("ALREADY_PLACED", "This order was already placed. No new order was made.",
                          order_id=order.id, total=order.total, eta_minutes=order.eta_minutes,
                          status=_detail(order).status)

        # Check 3
        if issued.expires_at <= datetime.now(UTC):
            return refuse("CONFIRMATION_EXPIRED", "The confirmation is over 10 minutes old. Preview again.")

        # Check 4. The cart must also still be open: two previews of one cart have two valid IDs.
        changed = "Something changed since the preview. Call preview_order and ask the user again."
        cart = await s.scalar(select(Cart).where(Cart.id == issued.cart_id).with_for_update())
        rows = await carts.lines(s, cart.id)
        if cart.status != "active" or _cart_hash(rows) != issued.cart_hash:
            return refuse("CART_CHANGED", changed)

        # PRD 7.3: the profile, dish or restaurant may have changed since the preview.
        profile = await s.scalar(
            select(Profile).where(Profile.user_id == user_id).with_for_update(read=True))
        restaurant = await s.get_one(Restaurant, cart.restaurant_id)
        group = await s.get_one(Group, cart.group_id, with_for_update=True) if cart.group_id else None
        party = await load_party(s, profile, cart.group_id, issued.snapshot["exclude_allergens"],
                                 issued.snapshot["veg_only"])
        if reason := _first_refusal(rows, restaurant, party):
            return refuse(*reason)
        if _profile_hash(profile, party) != issued.snapshot["profile_hash"]:
            return refuse("CART_CHANGED", changed)

        order = Order(id=secrets.token_hex(8), user_id=user_id, preview_id=issued.id,
                      snapshot=issued.snapshot, total=issued.total, eta_minutes=issued.eta_minutes,
                      address=profile.address, placed_at=datetime.now(UTC))
        s.add(order)
        cart.status = "ordered"
        if group:
            group.status = "ordered"
        return OrderResult(order_id=order.id, status="PLACED", total=order.total, eta_minutes=order.eta_minutes,
                           message=f"Order placed. It should arrive in about {order.eta_minutes} minutes.")


def history(placed_at: datetime, cancelled_at: datetime | None, now: datetime) -> list[StatusChange]:
    """The simulator (PRD 13). Status is worked out from the clock, so nothing runs in the background."""
    end = cancelled_at or now
    steps = [StatusChange(status=name, at=placed_at + timedelta(seconds=seconds / config.SIM_SPEED))
             for name, seconds in STAGES.items()]
    # An order always has its first status, even if two servers' clocks disagree slightly.
    steps = steps[:1] + [step for step in steps[1:] if step.at <= end]
    if cancelled_at:
        steps.append(StatusChange(status="CANCELLED", at=cancelled_at))
    return steps


def _detail(order: Order) -> OrderDetail:
    now = datetime.now(UTC)
    steps = history(order.placed_at, order.cancelled_at, now)
    delivered = order.placed_at + timedelta(seconds=STAGES["DELIVERED"] / config.SIM_SPEED)
    return OrderDetail(
        order_id=order.id, status=steps[-1].status, history=steps, total=order.total,
        eta_minutes=order.eta_minutes, address=order.address,
        restaurant_name=order.snapshot["restaurant_name"], items=order.snapshot["items"],
        seconds_left=None if order.cancelled_at else max(0, math.ceil((delivered - now).total_seconds())))


NO_ORDER = OrderDetail(ok=False, code="NOT_FOUND", message="No order found.")


async def track(user_id: int, order_id: str | None = None) -> OrderDetail:
    """One order, or the latest if no ID is given."""
    query = select(Order).where(Order.user_id == user_id).order_by(Order.placed_at.desc()).limit(1)
    if order_id is not None:
        query = query.where(Order.id == order_id)
    async with Session() as s:
        order = await s.scalar(query)
    return _detail(order) if order else NO_ORDER


async def recent(user_id: int, limit: int = 50) -> OrderList:
    async with Session() as s:
        found = await s.scalars(select(Order).where(Order.user_id == user_id)
                                .order_by(Order.placed_at.desc()).limit(limit))
        return OrderList(orders=[_detail(o) for o in found])


async def cancel(user_id: int, order_id: str) -> OrderDetail:
    async with Session.begin() as s:
        order = await s.scalar(select(Order).where(
            Order.id == order_id, Order.user_id == user_id).with_for_update())
        if order is None:
            return NO_ORDER
        shown = _detail(order)
        if shown.status == "CANCELLED":
            return shown.model_copy(update={"message": "This order was already cancelled."})
        if shown.status not in CAN_CANCEL:
            return shown.model_copy(update={"ok": False, "code": "CANNOT_CANCEL", "message": (
                f"It's too late to cancel: the order is {shown.status.replace('_', ' ').lower()}.")})
        order.cancelled_at = datetime.now(UTC)
        return _detail(order).model_copy(update={"message": "Order cancelled."})
