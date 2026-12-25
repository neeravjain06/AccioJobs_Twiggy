"""Group orders (PRD 10). A guest token reaches only this file: view the group, change your own dishes."""
import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update

from app.db.models import CartItem, Group, GroupMember, Profile
from app.db.session import Session
from app.services import cart as carts
from app.services import search
from app.services.results import CartResult, GroupResult, MenuResult, SearchResult
from app.services.safety import parse_allergens

LINK_LIFETIME = timedelta(hours=2)
MAX_MEMBERS = 8
NO_GROUP = GroupResult(ok=False, code="NOT_FOUND", message="This group order doesn't exist or has ended.")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def start(user_id: int) -> GroupResult:
    """Turn the user's cart into a group cart. Dishes already in it become the host's own."""
    async with Session.begin() as s:
        cart = await carts.lock_active(s, user_id)
        if cart.group_id is None:
            group = Group(id=secrets.token_urlsafe(16), host_user_id=user_id,
                          expires_at=datetime.now(UTC) + LINK_LIFETIME)
            s.add(group)
            await s.flush()
            host = GroupMember(group_id=group.id, name="Host", is_host=True)
            s.add(host)
            await s.flush()
            cart.group_id = group.id
            await s.execute(update(CartItem).where(CartItem.cart_id == cart.id).values(member_id=host.id))
    return await view(user_id)


async def view(user_id: int) -> GroupResult:
    """The host's view, with the share code."""
    async with Session() as s:
        group = await s.scalar(select(Group).where(Group.host_user_id == user_id, Group.status == "active"))
        if group is None:
            return NO_GROUP
        host = await s.scalar(select(GroupMember.id).where(GroupMember.group_id == group.id, GroupMember.is_host))
    return GroupResult(status=group.status, share_code=group.id, you=host, expires_at=group.expires_at,
                       cart=await carts.view(user_id))


async def end(user_id: int) -> GroupResult:
    """Stop the group order. This empties the cart, since most dishes in it are other people's."""
    async with Session.begin() as s:
        cart = await carts.lock_active(s, user_id)
        if cart.group_id is None:
            return NO_GROUP
        (await s.get_one(Group, cart.group_id)).status = "ended"
        await s.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
        cart.group_id = cart.restaurant_id = None
        return GroupResult(status="ended", message="The group order has ended and the cart is empty.")


async def _open_group(s, code: str, lock: bool = False) -> Group | None:
    query = select(Group).where(Group.id == code, Group.status == "active", Group.expires_at > datetime.now(UTC))
    return await s.scalar(query.with_for_update() if lock else query)


async def is_open(code: str) -> bool:
    async with Session() as s:
        return await _open_group(s, code) is not None


async def join(code: str, name: str, diet: str, allergens=()) -> tuple[str | None, GroupResult]:
    """Returns the guest's token. It opens this group and nothing else."""
    known, unverified = parse_allergens(allergens)
    async with Session.begin() as s:
        group = await _open_group(s, code, lock=True)
        if group is None:
            return None, NO_GROUP
        names = list(await s.scalars(select(func.lower(GroupMember.name)).where(GroupMember.group_id == group.id)))
        if len(names) >= MAX_MEMBERS:
            return None, GroupResult(ok=False, code="INVALID_INPUT", message=f"This group is full: {MAX_MEMBERS} people at most.")
        if name.lower() in names:
            return None, GroupResult(ok=False, code="INVALID_INPUT", message="Someone here already uses that name.")
        token = secrets.token_urlsafe(32)
        s.add(GroupMember(group_id=group.id, name=name, diet=diet, allergens=sorted(known),
                          unverified_allergens=sorted(unverified), token_hash=_hash(token)))
    return token, await guest_view(token)


async def _guest(token: str) -> tuple[GroupMember, Group] | None:
    async with Session() as s:
        row = (await s.execute(select(GroupMember, Group).join(Group, Group.id == GroupMember.group_id)
                               .where(GroupMember.token_hash == _hash(token)))).first()
        return tuple(row) if row else None


async def guest_view(token: str) -> GroupResult:
    found = await _guest(token)
    if found is None or found[1].status == "ended":
        return NO_GROUP
    member, group = found
    if group.status == "ordered":
        return GroupResult(status="ordered", you=member.id, message="The host has placed this order.")
    return GroupResult(status=group.status, you=member.id, expires_at=group.expires_at,
                       cart=await carts.view(group.host_user_id))


async def _active_guest(token: str) -> tuple[GroupMember, Group] | None:
    found = await _guest(token)
    if found and found[1].status == "active" and found[1].expires_at > datetime.now(UTC):
        return found
    return None


async def guest_restaurants(token: str, query: str = "") -> SearchResult:
    found = await _active_guest(token)
    if found is None:
        return SearchResult(ok=False, code=NO_GROUP.code, message=NO_GROUP.message)
    return await search.search(found[1].host_user_id, query=query, limit=10)


async def guest_menu(token: str, restaurant_id: str) -> MenuResult:
    found = await _active_guest(token)
    if found is None:
        return MenuResult(ok=False, code=NO_GROUP.code, message=NO_GROUP.message)
    return await search.menu(found[1].host_user_id, restaurant_id, member_id=found[0].id)


async def guest_add(token: str, dish_id: str, quantity: int = 1, mode: str = "add") -> CartResult:
    """A guest's dish goes in under their own name. They can't touch anyone else's or empty the cart."""
    found = await _active_guest(token)
    if found is None:
        return CartResult(ok=False, code=NO_GROUP.code, message=NO_GROUP.message)
    return await carts.add(found[1].host_user_id, dish_id, quantity, mode, member_id=found[0].id)
