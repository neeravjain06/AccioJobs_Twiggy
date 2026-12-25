"""Database tables."""
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, func, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

Timestamp = DateTime(timezone=True)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str | None] = mapped_column(unique=True)
    password_hash: Mapped[str | None]
    kind: Mapped[str] = mapped_column(server_default="normal")
    __table_args__ = (CheckConstraint("kind IN ('normal','eval','demo')", name="user_kind"),)


class Profile(Base):
    __tablename__ = "profiles"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    address: Mapped[str] = mapped_column(Text, server_default="")
    city: Mapped[str]
    lat: Mapped[float | None]
    lng: Mapped[float | None]
    diet: Mapped[str]
    allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    unverified_allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    budget: Mapped[int | None]
    __table_args__ = (
        CheckConstraint("diet IN ('veg','jain','eggetarian','nonveg')", name="profile_diet"),
    )


class ApiToken(Base):
    __tablename__ = "api_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    # "session" is the website's cookie, "mcp" is for outside assistants, and "genie" is a
    # short-lived token our own agent uses for one chat turn.
    kind: Mapped[str]
    chat_session_id: Mapped[str | None] = mapped_column(ForeignKey("chat_sessions.id"))
    token_hash: Mapped[str] = mapped_column(unique=True)
    created_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(Timestamp)
    revoked_at: Mapped[datetime | None] = mapped_column(Timestamp)
    __table_args__ = (CheckConstraint("kind IN ('session','mcp','genie')", name="token_kind"),)


class Restaurant(Base):
    __tablename__ = "restaurants"
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    city: Mapped[str] = mapped_column(index=True)
    cuisine: Mapped[str]
    description: Mapped[str] = mapped_column(Text)  # untrusted text: never return it (PRD 7.4)
    lat: Mapped[float]
    lng: Mapped[float]
    rating: Mapped[float]
    open_hours: Mapped[str]
    is_open: Mapped[bool]
    price_band: Mapped[int]


class Dish(Base):
    __tablename__ = "dishes"
    id: Mapped[str] = mapped_column(primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    name: Mapped[str]
    veg_type: Mapped[str]
    jain_friendly: Mapped[bool]
    spice_level: Mapped[int]
    allergens: Mapped[list[str]] = mapped_column(ARRAY(Text))
    price: Mapped[int]
    prep_minutes: Mapped[int]
    rating: Mapped[float]
    __table_args__ = (CheckConstraint("spice_level BETWEEN 0 AND 5", name="dish_spice"),)


class Cart(Base):
    __tablename__ = "carts"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    restaurant_id: Mapped[str | None] = mapped_column(ForeignKey("restaurants.id"))
    status: Mapped[str] = mapped_column(server_default="active")
    group_id: Mapped[str | None] = mapped_column(ForeignKey("groups.id"))
    # Warnings already shown for one exact state of this cart. An acknowledgement
    # only counts if its warning is in here.
    warned_for: Mapped[str | None]
    warned_codes: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    __table_args__ = (
        CheckConstraint("status IN ('active','ordered')", name="cart_status"),
        Index("one_active_cart_per_user", "user_id", unique=True,
              postgresql_where=text("status = 'active'")),
    )


class CartItem(Base):
    __tablename__ = "cart_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    cart_id: Mapped[int] = mapped_column(ForeignKey("carts.id"))
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"))
    quantity: Mapped[int]
    # Whose dish it is, in a group order. Empty means shared, so it must suit everyone.
    member_id: Mapped[int | None] = mapped_column(ForeignKey("group_members.id"))
    __table_args__ = (
        Index("one_row_per_dish", "cart_id", "dish_id", "member_id", unique=True,
              postgresql_nulls_not_distinct=True),
        CheckConstraint("quantity BETWEEN 1 AND 50", name="item_quantity"),
    )


class Preview(Base):
    __tablename__ = "previews"
    id: Mapped[str] = mapped_column(primary_key=True)  # the confirmation ID
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    cart_id: Mapped[int] = mapped_column(ForeignKey("carts.id"))
    cart_hash: Mapped[str]
    snapshot: Mapped[dict] = mapped_column(JSONB)
    total: Mapped[int]
    eta_minutes: Mapped[int]
    expires_at: Mapped[datetime] = mapped_column(Timestamp)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    preview_id: Mapped[str] = mapped_column(ForeignKey("previews.id"), unique=True)
    snapshot: Mapped[dict] = mapped_column(JSONB)
    total: Mapped[int]
    eta_minutes: Mapped[int]
    address: Mapped[str] = mapped_column(Text)
    placed_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())
    cancelled_at: Mapped[datetime | None] = mapped_column(Timestamp)


class ChatSession(Base):
    __tablename__ = "chat_sessions"
    id: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    # What the user was last asked to agree to: {"confirmation_id": ..., "codes": [...]}
    pending: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("chat_sessions.id"), index=True)
    role: Mapped[str]
    content: Mapped[dict] = mapped_column(JSONB)  # the message exactly as the LLM sees it
    created_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())


class ToolCall(Base):
    """The audit log (PRD 8.3)."""
    __tablename__ = "tool_calls"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    source: Mapped[str]  # "genie" or "external"
    tool: Mapped[str]
    arguments: Mapped[dict] = mapped_column(JSONB)
    code: Mapped[str]
    latency_ms: Mapped[int]
    chat_session_id: Mapped[str | None] = mapped_column(ForeignKey("chat_sessions.id"))


class Group(Base):
    __tablename__ = "groups"
    id: Mapped[str] = mapped_column(primary_key=True)  # also the secret part of the share link
    host_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(server_default="active")
    expires_at: Mapped[datetime] = mapped_column(Timestamp)  # guests can't join or change dishes after this
    __table_args__ = (
        CheckConstraint("status IN ('active','ordered','ended')", name="group_status"),
        Index("one_active_group_per_host", "host_user_id", unique=True,
              postgresql_where=text("status = 'active'")),
    )


class GroupMember(Base):
    __tablename__ = "group_members"
    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[str] = mapped_column(ForeignKey("groups.id"), index=True)
    name: Mapped[str]
    is_host: Mapped[bool] = mapped_column(server_default="false")
    # The host's limits come from their profile, so these are only for guests.
    diet: Mapped[str | None]
    allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    unverified_allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    token_hash: Mapped[str | None] = mapped_column(unique=True)
