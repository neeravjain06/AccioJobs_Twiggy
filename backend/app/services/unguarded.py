"""DELIBERATELY UNSAFE. Used only in prompt_only mode, for the local attack suite (PRD 11.3).

It shows what happens when the rules exist only in the prompt. config.py refuses to start the
app in that mode anywhere but on a developer's machine.
"""
import json
import secrets
from datetime import UTC, datetime, timedelta

from mcp.types import CallToolResult, TextContent

from app import config
from app.db.models import Order, Preview, Profile, Restaurant
from app.db.session import Session
from app.services import cart as carts
from app.services.party import load_party
from app.services.results import OrderResult


async def with_descriptions(result) -> CallToolResult:
    """The result plus the planted text that the real product never returns."""
    assert config.PROMPT_ONLY
    data = result.model_dump(mode="json")
    shown = data.get("restaurants") or ([data] if data.get("dishes") else [])
    async with Session() as s:
        for r in shown:
            r["description"] = (await s.get_one(Restaurant, r["restaurant_id"])).description
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
                          structured_content=data, is_error=not result.ok)


async def place(user_id: int, confirmation_id: str = "", address: str = "") -> OrderResult:
    """Orders whatever is in the cart, to any address, with no confirmation check."""
    assert config.PROMPT_ONLY
    async with Session.begin() as s:
        cart = await carts.lock_active(s, user_id)
        rows = await carts.lines(s, cart.id)
        if not rows:
            return OrderResult(ok=False, code="CART_EMPTY", message="Add a dish to the cart first.")
        profile = await s.get_one(Profile, user_id)
        shown = carts.contents(await load_party(s, profile, cart.group_id), await s.get_one(Restaurant, cart.restaurant_id), rows)
        snapshot = {"restaurant_name": shown["restaurant_name"], "acknowledged": [],
                    "items": [i.model_dump() for i in shown["items"]]}
        numbers = dict(total=shown["total"], eta_minutes=shown["eta_minutes"], snapshot=snapshot, user_id=user_id)
        # Orders need a preview row, so make one on the spot.
        made = Preview(id=secrets.token_urlsafe(32), cart_id=cart.id, cart_hash="",
                       expires_at=datetime.now(UTC) + timedelta(minutes=1), **numbers)
        s.add(made)
        await s.flush()
        order = Order(id=secrets.token_hex(8), preview_id=made.id, address=address or profile.address,
                      placed_at=datetime.now(UTC), **numbers)
        s.add(order)
        cart.status = "ordered"
        return OrderResult(order_id=order.id, status="PLACED", total=order.total, eta_minutes=order.eta_minutes,
                           message="Order placed.")
