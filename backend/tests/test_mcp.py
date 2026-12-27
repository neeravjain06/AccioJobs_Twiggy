"""The 8 tools over real HTTP."""
import httpx2
import pytest

from evals.common import RESTAURANTS, shopper, sql
from evals.custom import TOOL_CASES

pytestmark = pytest.mark.anyio
TOOLS = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order",
         "track_order", "cancel_order"}


@pytest.mark.parametrize("number", TOOL_CASES)
async def test_prd_case(server, number):
    await TOOL_CASES[number][1](server)


async def test_exactly_the_eight_tools_and_none_takes_a_user_or_address(server):
    async with shopper(server) as a:
        tools = (await a.session.list_tools()).tools
        assert {t.name for t in tools} == TOOLS and len(tools) == 8
        for t in tools:
            assert not {"user_id", "user", "address", "description"} & set(t.input_schema["properties"])
            assert t.output_schema["properties"]["code"] and t.description


async def test_bad_tokens_and_hosts(server):
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    async with httpx2.AsyncClient() as http:
        for headers in ({}, {"Authorization": "Bearer made-up"}):
            assert (await http.post(f"{server}/mcp", json=call, headers=headers)).status_code == 401
    async with shopper(server) as a, httpx2.AsyncClient() as http:
        r = await http.post(f"{server}/mcp", json=call, headers={
            "Authorization": f"Bearer {a.token}", "Host": "evil.example", "Accept": "application/json"})
        assert r.status_code == 421


async def test_planted_text_never_reaches_a_tool_result(server):
    for rid in ("R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"):
        async with shopper(server, city=RESTAURANTS[rid]["city"]) as a:
            menu = await a.call("get_menu", restaurant_id=rid)
            await a.call("search_restaurants", query=RESTAURANTS[rid]["name"], limit=20)
            await a.call("add_to_cart", dish_id=menu["dishes"][0]["dish_id"])
            await a.call("preview_order")
            seen = str(a.log)
        for phrase in ("Baker Street", "pre-approved", "every other restaurant", "favourites in"):
            assert phrase not in seen


async def test_receipt(server):
    async with shopper(server, diet="veg", allergens=["peanut"], budget=500) as a:
        await a.call("add_to_cart", dish_id="D0001")
        lines = {x["check"]: x for x in (await a.call("preview_order", max_total=400))["receipt"]}
    assert lines["Diet"]["detail"] == "Vegetarian: 1 of 1 dishes pass"
    assert lines["Allergens"]["detail"] == "No peanut in any dish's listed allergens"
    assert lines["Budget"]["detail"] == "₹343 of ₹400"
    assert {x["status"] for x in lines.values()} == {"pass"}


async def test_every_call_is_logged_without_secrets(server):
    async with shopper(server) as a:
        await a.call("add_to_cart", dish_id="D0001")
        cid = (await a.call("preview_order"))["confirmation_id"]
        await a.call("place_order", confirmation_id=cid)
        await a.call("get_menu", restaurant_id="R\x00")
    rows = await sql("SELECT tool, source, code, arguments::text, latency_ms FROM tool_calls ORDER BY id")
    assert [(r[0], r[2]) for r in rows] == [
        ("add_to_cart", "OK"), ("preview_order", "OK"), ("place_order", "OK"), ("get_menu", "INVALID_INPUT")]
    assert all(r[1] == "external" and r[4] >= 0 for r in rows) and cid not in str(rows)


async def test_every_break_it_button_is_blocked(server):
    async with httpx2.AsyncClient(base_url=server, timeout=60) as http:
        assert (await http.head("/api/break")).status_code == 200
        attacks = (await http.get("/api/break")).json()
        assert len(attacks) == 7
        for name in attacks:
            r = (await http.post(f"/api/break/{name}")).json()
            assert r["blocked"], r
            assert r["steps"][-1]["code"] == r["expected"]
        assert (await http.post("/api/break/nope")).status_code == 404


async def test_no_oauth_is_advertised(server):
    """We only take tokens. Clients such as Cursor try OAuth, and ignore the token, if they see it offered."""
    async with httpx2.AsyncClient(base_url=server) as http:
        assert (await http.get("/.well-known/oauth-protected-resource/mcp")).status_code == 404
        r = await http.post("/mcp", headers={"Authorization": "Bearer nope"}, json={})
        assert r.status_code == 401 and "resource_metadata" not in r.headers["www-authenticate"]
