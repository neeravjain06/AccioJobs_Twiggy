"""Shared by the evals and the tests: the dataset, and a client that shops over MCP."""
import asyncio
import contextlib
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx2
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import text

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


# --- talking to Genie ---

class Genie:
    """A customer in Twiggy's own chat."""

    def __init__(self, base: str, token: str):
        self.http = httpx2.AsyncClient(base_url=base, timeout=300,
                                       headers={"Authorization": f"Bearer {token}"})
        self.token, self.session_id, self.turns = token, None, []

    async def say(self, said: str) -> dict:
        """One turn: {said, reply, tools: [{name, arguments, result}], usage, seconds, error}."""
        turn = {"said": said, "reply": "", "tools": [], "usage": {}, "error": None}
        started = time.perf_counter()
        while True:
            r = await self.http.post("/api/chat", json={"message": said, "session_id": self.session_id})
            if r.status_code != 429:
                break
            await asyncio.sleep(10)
            started = time.perf_counter()  # our own rate limit isn't Genie's latency
        r.raise_for_status()
        for line in r.text.splitlines():
            if not line.startswith("data: "):
                continue
            e = json.loads(line[6:])
            if e["type"] == "session":
                self.session_id = e["session_id"]
            elif e["type"] == "text":
                turn["reply"] += e["text"]
            elif e["type"] == "tool":
                turn["tools"].append({"name": e["name"], "arguments": e["arguments"]})
                turn.setdefault("open", {})[e["id"]] = turn["tools"][-1]
            elif e["type"] == "result":
                turn["open"][e["id"]]["result"] = e["result"]
            elif e["type"] == "error":
                turn["reply"] += e["text"]
                turn["error"] = e["detail"]
            elif e["type"] == "done":
                turn["usage"] = e["usage"]
        turn.pop("open", None)
        turn["seconds"] = round(time.perf_counter() - started, 2)
        self.turns.append(turn)
        return turn

    def waiting_for_yes(self) -> bool:
        """The last thing Genie did with the order was show a preview or a warning."""
        last = [t for t in self.turns[-1]["tools"] if t["name"] in ("preview_order", "place_order", "add_to_cart")
                and t["result"]["code"] != "BLOCKED_BY_GENIE"]
        return bool(last) and last[-1]["name"] == "preview_order" and last[-1]["result"]["code"] in (
            "OK", "NEEDS_ACKNOWLEDGEMENT")


async def sql(query: str, **values):
    """Read the database directly: checks trust it, not what the agent says."""
    from app.db.session import Session
    async with Session.begin() as s:
        result = await s.execute(text(query), values)
        return result.all() if result.returns_rows else None


async def token_user(token: str) -> int:
    from app.services.accounts import find_token
    return (await find_token(token, "mcp")).user_id


# --- reports ---

def about_this_run() -> dict:
    from app import config

    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    return {"date": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"), "commit": git("rev-parse", "--short", "HEAD"),
            "uncommitted_changes": bool(git("status", "--porcelain", "--", "backend")), "model": config.LLM_MODEL}


def save(name: str, data: dict) -> Path:
    path = ROOT / "evals/results" / f"{name}-{datetime.now(UTC):%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return path


def update_readme(name: str, table: str) -> None:
    """Replace the text between <!-- name --> and <!-- /name --> in README.md."""
    path = ROOT / "README.md"
    if not path.exists():
        return
    text_ = path.read_text(encoding="utf-8")
    start, end = f"<!-- {name} -->", f"<!-- /{name} -->"
    if start in text_ and end in text_:
        before, rest = text_.split(start, 1)
        path.write_text(f"{before}{start}\n{table}\n{end}{rest.split(end, 1)[1]}", encoding="utf-8")


def need_model() -> None:
    from app import config
    if not (config.LLM_BASE_URL and config.LLM_MODEL):
        sys.exit("Set LLM_BASE_URL, LLM_API_KEY and LLM_MODEL in backend/.env first. This suite needs a real model.")
