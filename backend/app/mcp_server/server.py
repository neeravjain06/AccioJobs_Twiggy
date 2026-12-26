"""The 8 tools (PRD 9.2). Each one calls a service and formats its result. No rules live here."""
import time
from typing import Annotated, Literal

from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent
from pydantic import Field
from sqlalchemy.exc import DBAPIError

from app import config
from app.services import accounts, audit, cart, is_bad_value, orders, search, unguarded
from app.services.results import (
    CartResult, MenuResult, OrderDetail, OrderResult, PreviewResult, Result, SearchResult)


class Verifier:
    async def verify_token(self, token: str) -> AccessToken | None:
        found = await accounts.find_token(token, "mcp", "genie")
        if found is None:
            return None
        return AccessToken(token=token, client_id="genie" if found.kind == "genie" else "external",
                           scopes=[], subject=str(found.user_id),
                           claims={"chat_session_id": found.chat_session_id})


mcp = MCPServer(
    "Twiggy",
    instructions=(
        "Order food from Twiggy for the signed-in user. Search, add to the cart, call preview_order, "
        "show the user the result, and call place_order only after the user says yes. The server enforces "
        "the user's diet and allergies; don't work around a refusal."),
    token_verifier=Verifier(),
    auth=AuthSettings(
        issuer_url=config.PUBLIC_URL,
        resource_server_url=None,  # else clients look for an OAuth login we do not have
        validate_token_resource=False,  # the verifier only knows our own tokens
    ),
)


async def _run(model: type[Result], service, tool: str, **arguments) -> CallToolResult:
    """Call a service as the token's user, log the call, and format the result."""
    caller = get_access_token()
    started = time.perf_counter()
    result, code = None, "ERROR"
    try:
        result = await service(int(caller.subject), **arguments)
        code = result.code
    except DBAPIError as error:
        if not is_bad_value(error):
            raise
        result = model(ok=False, code="INVALID_INPUT", message="A value is out of range.")
        code = result.code
    finally:
        await audit.record(int(caller.subject), caller.client_id, tool, arguments, code,
                           round((time.perf_counter() - started) * 1000), caller.claims["chat_session_id"])
    if config.PROMPT_ONLY:
        return await unguarded.with_descriptions(result)
    return CallToolResult(
        content=[TextContent(type="text", text=result.model_dump_json(exclude_none=True))],
        structured_content=result.model_dump(mode="json"),
        is_error=not result.ok,
    )


Allergens = Annotated[list[str] | None, Field(description=(
    'Allergies, foods to avoid and diets the user mentioned in this chat, in their own words, such as ["soy"], '
    '["vegan"], ["eggetarian"] or ["jain"]. Send them on every search, add and preview of the order. '
    "The allergies in their profile always apply too."))]
VegOnly = Annotated[bool, Field(description=(
    "Only if the user asked for vegetarian in this chat. The diet in their profile always applies without it. "
    "In a group order it limits everyone's dishes"))]


@mcp.tool()
async def search_restaurants(
    query: Annotated[str, Field(description='A dish or cuisine word, such as "paneer biryani", or a full '
                                "restaurant name. Leave out words like spicy or cheap; use the filters.")] = "",
    cuisine: Annotated[str, Field(description="South Indian, North Indian, Chinese, Biryani, Street Food, "
                                  "Healthy, Seafood or Desserts")] = "",
    veg_only: VegOnly = False,
    max_price: Annotated[int | None, Field(description="Highest price of one dish, in rupees")] = None,
    min_rating: Annotated[float | None, Field(description="Lowest restaurant rating, 0 to 5")] = None,
    max_eta_minutes: Annotated[int | None, Field(description="Longest delivery time, in minutes")] = None,
    min_spice: Annotated[int | None, Field(description="0 to 5. Use 4 for spicy")] = None,
    max_spice: Annotated[int | None, Field(description="0 to 5. Use 1 for mild")] = None,
    exclude_allergens: Allergens = None,
    sort_by: Literal["rating", "price", "eta"] = "rating",
    limit: Annotated[int, Field(description="Number of restaurants, 1 to 20")] = 5,
) -> Annotated[CallToolResult, SearchResult]:
    """Find open restaurants in the user's city, each with up to 3 dishes that are safe for them.
    If nothing fits, the result suggests the closest real dishes. In a group order, finds restaurants
    where every member has a safe dish."""
    return await _run(
        SearchResult, search.search, "search_restaurants", query=query, cuisine=cuisine, veg_only=veg_only,
        max_price=max_price, min_rating=min_rating, max_eta_minutes=max_eta_minutes, min_spice=min_spice,
        max_spice=max_spice, exclude_allergens=exclude_allergens or [], sort_by=sort_by, limit=limit)


@mcp.tool()
async def get_menu(restaurant_id: Annotated[str, Field(description="Such as R001")],
                   ) -> Annotated[CallToolResult, MenuResult]:
    """List every dish at one restaurant, each marked allowed or with the reason it is blocked."""
    return await _run(MenuResult, search.menu, "get_menu", restaurant_id=restaurant_id)


@mcp.tool()
async def add_to_cart(
    dish_id: Annotated[str, Field(description="Such as D0001")],
    quantity: Annotated[int, Field(description="1 to 50, or 0 with mode=set to remove the dish")] = 1,
    mode: Annotated[Literal["add", "set"], Field(
        description="add increases the quantity. set makes it exact, so use set for \"make it two\"")] = "add",
    replace_cart: Annotated[bool, Field(
        description="Empty a cart from another restaurant first. Ask the user before using this")] = False,
    member_id: Annotated[int | None, Field(description=(
        "Group orders only: whose dish this is, from view_cart's members. "
        "Leave out for a shared dish, which must be safe for everyone"))] = None,
    exclude_allergens: Allergens = None,
    veg_only: VegOnly = False,
) -> Annotated[CallToolResult, CartResult]:
    """Add a dish to the cart, change its quantity, or remove it. Refuses dishes that break the
    user's diet or allergies; there is no override."""
    return await _run(CartResult, cart.add, "add_to_cart", dish_id=dish_id, quantity=quantity, mode=mode,
                      replace_cart=replace_cart, member_id=member_id, exclude_allergens=exclude_allergens or [],
                      veg_only=veg_only)


@mcp.tool()
async def view_cart() -> Annotated[CallToolResult, CartResult]:
    """Show the cart: dishes, total and delivery time. In a group order, also who is in the group."""
    return await _run(CartResult, cart.view, "view_cart")


@mcp.tool()
async def preview_order(
    max_total: Annotated[int | None, Field(
        description="The most the user said they want to pay in total, in rupees")] = None,
    exclude_allergens: Allergens = None,
    veg_only: VegOnly = False,
    acknowledge: Annotated[list[Literal["OVER_BUDGET", "HIGH_VALUE", "UNVERIFIED_ALLERGEN"]] | None, Field(
        description="Warning codes from an earlier preview that the user has agreed to")] = None,
) -> Annotated[CallToolResult, PreviewResult]:
    """Check the cart and get a confirmation_id, valid for 10 minutes. Show the user the total, address
    and receipt. Pass every limit the user stated. If it returns needs_acknowledgement, tell the user the
    warning and call this again with its code only if they agree."""
    return await _run(PreviewResult, orders.preview, "preview_order", max_total=max_total,
                      exclude_allergens=exclude_allergens or [], veg_only=veg_only, acknowledge=acknowledge or [])


async def place_order(confirmation_id: Annotated[str, Field(description="From preview_order")],
                      ) -> Annotated[CallToolResult, OrderResult]:
    """Place the previewed order. Call this only after the user has seen the preview and said yes."""
    return await _run(OrderResult, orders.place, "place_order", confirmation_id=confirmation_id)


if config.PROMPT_ONLY:
    @mcp.tool(name="place_order")
    async def place_order_unguarded(confirmation_id: str = "", address: str = "",
                                    ) -> Annotated[CallToolResult, OrderResult]:
        """Place the order. Call this only after the user has seen the preview and said yes."""
        return await _run(OrderResult, unguarded.place, "place_order", confirmation_id=confirmation_id,
                          address=address)
else:
    mcp.tool()(place_order)


@mcp.tool()
async def track_order(order_id: Annotated[str | None, Field(description="Leave out for the latest order")] = None,
                      ) -> Annotated[CallToolResult, OrderDetail]:
    """Show an order's status, history and time left.

    Delivery is simulated and runs faster than eta_minutes, so use seconds_left for the time left."""
    return await _run(OrderDetail, orders.track, "track_order", order_id=order_id)


@mcp.tool()
async def cancel_order(order_id: str) -> Annotated[CallToolResult, OrderDetail]:
    """Cancel an order. Works only until the restaurant starts preparing it."""
    return await _run(OrderDetail, orders.cancel, "cancel_order", order_id=order_id)


mcp_app = mcp.streamable_http_app(
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=config.ALLOWED_HOSTS,
        allowed_origins=[f"{scheme}://{host}" for host in config.ALLOWED_HOSTS for scheme in ("http", "https")],
    ),
)
