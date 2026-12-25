"""Whose limits apply to a dish: one person's normally, or a group's (PRD 10)."""
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import select

from app.db.models import GroupMember
from app.services.results import Member
from app.services.safety import Limits


@dataclass
class Party:
    profile: object  # the user who pays; for a group, the host
    members: list[GroupMember] = field(default_factory=list)  # empty unless this is a group order
    exclude_allergens: tuple[str, ...] = ()  # limits stated in the message apply to every dish
    veg_only: bool = False

    def limits(self, member_id: int | None) -> Limits:
        """One member's limits. For a shared dish (None), everyone's together."""
        who = [m for m in self.members if member_id in (None, m.id)]
        each = [Limits.of(self.profile if m.is_host else m, self.exclude_allergens, self.veg_only) for m in who]
        if not each:
            return Limits.of(self.profile, self.exclude_allergens, self.veg_only)
        return Limits(frozenset().union(*(x.diets for x in each)), frozenset().union(*(x.allergens for x in each)),
                      frozenset().union(*(x.unverified for x in each)))

    def name(self, member_id: int | None) -> str | None:
        return next((m.name for m in self.members if m.id == member_id), None)

    def shown(self) -> list[Member]:
        found = []
        for m in self.members:
            limits = self.profile if m.is_host else m
            found.append(Member(member_id=m.id, name=m.name, is_host=m.is_host, diet=limits.diet,
                                allergens=limits.allergens, unverified_allergens=limits.unverified_allergens))
        return found


async def load_party(s, profile, group_id: str | None, exclude_allergens: Iterable[str] = (),
                     veg_only: bool = False) -> Party:
    members = list(await s.scalars(select(GroupMember).where(GroupMember.group_id == group_id)
                                   .order_by(GroupMember.id))) if group_id else []
    return Party(profile, members, tuple(exclude_allergens), veg_only)
