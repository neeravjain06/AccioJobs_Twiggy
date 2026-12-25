"""What services return. REST and MCP pass these through unchanged.

Every result has ok, code and message. Codes are listed in PRD 9.2.
"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class Result(BaseModel):
    ok: bool = True
    code: str = "OK"
    message: str = ""


class DishMatch(BaseModel):
    dish_id: str
    name: str
    price: int
    spice_level: int
    rating: float
    eta_minutes: int


class RestaurantMatch(BaseModel):
    restaurant_id: str
    name: str
    cuisine: str
    rating: float
    dishes: list[DishMatch]


class Suggestion(BaseModel):
    relaxed: str  # the one limit that was dropped to find this
    restaurant_id: str
    restaurant_name: str
    dish: DishMatch


class SearchResult(Result):
    restaurants: list[RestaurantMatch] = []
    suggestions: list[Suggestion] = []
    hidden_for_safety: int = 0


class MenuDish(DishMatch):
    veg_type: str
    jain_friendly: bool
    allergens: list[str]
    allowed: bool
    blocked_reason: str | None = None


class MenuResult(Result):
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    is_open: bool | None = None
    dishes: list[MenuDish] = []


class CartLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    price: int
    line_total: int


class CartResult(Result):
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    items: list[CartLine] = []
    total: int = 0
    eta_minutes: int | None = None


class Warning(BaseModel):
    code: str
    message: str


class ReceiptLine(BaseModel):
    check: str
    status: str  # "pass", "warning" or "unverified"
    detail: str


class PreviewResult(CartResult):
    receipt: list[ReceiptLine] = []
    address: str | None = None
    confirmation_id: str | None = None
    expires_at: datetime | None = None
    needs_acknowledgement: list[Warning] = []


class OrderResult(Result):
    order_id: str | None = None
    status: str | None = None
    total: int | None = None
    eta_minutes: int | None = None


class StatusChange(BaseModel):
    status: str
    at: datetime


class OrderDetail(OrderResult):
    restaurant_name: str | None = None
    items: list[CartLine] = []
    address: str | None = None
    history: list[StatusChange] = []
    seconds_left: int | None = None  # in simulator time, which runs faster than eta_minutes


class OrderList(Result):
    orders: list[OrderDetail] = []


class Activity(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    at: datetime
    source: str
    tool: str
    arguments: dict
    code: str
    latency_ms: int
    chat_session_id: str | None


class ActivityList(Result):
    calls: list[Activity] = []
