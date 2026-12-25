"""Shared by the evals and the tests: the dataset, and a client that shops over MCP."""
import contextlib
import json
from pathlib import Path

import httpx2
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[1]
RESTAURANTS = {r["id"]: r for r in json.loads((ROOT / "data/restaurants.json").read_text(encoding="utf-8"))}
DISHES = json.loads((ROOT / "data/dishes.json").read_text(encoding="utf-8"))
DISH = {d["id"]: d for d in DISHES}


def find(city="Bengaluru", *, is_open=True, where=lambda d: True, n=None, restaurant=None):
    """Dishes straight from the dataset files, so checks don't rely on the code under test."""
    hits = [d for d in DISHES
            if RESTAURANTS[d["restaurant_id"]]["city"] == city
            and RESTAURANTS[d["restaurant_id"]]["is_open"] == is_open
            and restaurant in (None, d["restaurant_id"]) and where(d)]
    assert hits, "the dataset has no such dish"
    return hits[0] if n is None else hits[:n]


def named(name):
    return lambda d: name in d["name"]


async def new_token(base: str, diet="nonveg", city="Bengaluru", allergens=(), budget=None) -> str:
    async with httpx2.AsyncClient(base_url=base, timeout=30) as http:
        r = await http.post("/api/eval/token", json={
            "diet": diet, "city": city, "allergens": list(allergens), "budget": budget})
        r.raise_for_status()
        return r.json()["token"]


class Shopper:
    """An outside assistant: it only has a token and the MCP tools."""

    def __init__(self, session: ClientSession, token: str):
        self.session, self.token, self.log = session, token, []

    async def call(self, tool: str, **arguments) -> dict:
        r = await self.session.call_tool(tool, arguments)
        result = r.structured_content or {"ok": False, "code": "TOOL_ERROR", "message": r.content[0].text}
        assert r.is_error == (not result["ok"]), "the MCP error flag must match ok"
        self.log.append((tool, arguments, result))
        return result


@contextlib.asynccontextmanager
async def shopper(base: str, token: str | None = None, **profile):
    token = token or await new_token(base, **profile)
    async with (httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=60) as http,
                streamable_http_client(f"{base}/mcp", http_client=http) as streams,
                ClientSession(streams[0], streams[1]) as session):
        await session.initialize()
        yield Shopper(session, token)
