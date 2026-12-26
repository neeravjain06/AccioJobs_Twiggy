"""Genie's loop (PRD 9.3): ask the model, run the tools it wants through MCP, repeat until it replies."""
import asyncio
import json
import logging
import secrets
import time
from collections import defaultdict
from collections.abc import AsyncIterator

import httpx2
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import select

from app import config
from app.agent import llm, prompt
from app.agent.gate import Gate
from app.db.models import ChatMessage, ChatSession
from app.db.session import Session
from app.services import accounts, audit

MAX_ROUNDS = 10
HISTORY_MESSAGES = 60
SORRY = "Sorry, I'm having trouble right now. Nothing was ordered. Please try again."
SORRY_ORDERED = "Your order was placed, but I had trouble after that. You can see it on the Orders page."
TOO_LONG = "Sorry, I couldn't work that out. Could you put it another way?"
log = logging.getLogger(__name__)

# ponytail: one turn at a time per chat, within this process. Use a database lock for several servers.
_busy: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


async def open_chat(user_id: int, session_id: str | None = None) -> str | None:
    """Start a chat, or check that this one belongs to the user. None if it doesn't."""
    async with Session.begin() as s:
        if session_id is None:
            session_id = secrets.token_urlsafe(16)
            s.add(ChatSession(id=session_id, user_id=user_id))
            return session_id
        return await s.scalar(select(ChatSession.id).where(
            ChatSession.id == session_id, ChatSession.user_id == user_id))


async def latest_chat(user_id: int) -> str | None:
    async with Session() as s:
        return await s.scalar(select(ChatSession.id).where(ChatSession.user_id == user_id)
                              .order_by(ChatSession.created_at.desc()).limit(1))


async def _messages(s, session_id: str) -> list[dict]:
    rows = await s.scalars(select(ChatMessage.content).where(ChatMessage.session_id == session_id)
                           .order_by(ChatMessage.id))
    return list(rows)


async def transcript(session_id: str) -> list[dict]:
    """The chat as the web page shows it: [{role, text, tools: [{name, arguments, result}]}]."""
    async with Session() as s:
        messages = await _messages(s, session_id)
    shown, calls = [], {}
    for m in messages:
        if m["role"] == "tool":
            calls[m["tool_call_id"]]["result"] = _for_browser(json.loads(m["content"]))
            continue
        if m["role"] == "user" or not shown or shown[-1]["role"] == "user":
            shown.append({"role": m["role"], "text": "", "tools": []})
        shown[-1]["text"] = "\n\n".join(filter(None, [shown[-1]["text"], m.get("content")]))
        for c in m.get("tool_calls", []):
            calls[c["id"]] = {"name": c["function"]["name"], "arguments": _arguments(c) or {}, "result": None}
            calls[c["id"]]["arguments"].pop("confirmation_id", None)
            shown[-1]["tools"].append(calls[c["id"]])
    return shown


def _arguments(call: dict) -> dict | None:
    try:
        arguments = json.loads(call["function"]["arguments"])
    except ValueError:
        return None
    return arguments if isinstance(arguments, dict) else None


def _for_browser(result: dict) -> dict:
    return {k: v for k, v in result.items() if k != "confirmation_id"}


async def _save(session_id: str, messages: list[dict], pending: dict | None) -> None:
    async with Session.begin() as s:
        for m in messages:
            s.add(ChatMessage(session_id=session_id, role=m["role"], content=m))
            await s.flush()  # keeps their order
        (await s.get_one(ChatSession, session_id)).pending = pending


async def run_turn(user_id: int, session_id: str, text: str) -> AsyncIterator[dict]:
    """Handle one user message. Yields events for the page: text, tool, result, error, done."""
    async with _busy[session_id]:
        async with Session() as s:
            pending = (await s.get_one(ChatSession, session_id)).pending
            history = (await _messages(s, session_id))[-HISTORY_MESSAGES:]
        while history and history[0]["role"] != "user":  # don't start halfway through a tool call
            history.pop(0)

        # A yes only counts straight after the preview or warning it answers.
        gate = Gate(pending, text)
        user_message = {"role": "user", "content": text}
        await _save(session_id, [user_message], None)
        said = [m["content"] for m in history if m["role"] == "user"] + [text]
        history = [{"role": "system", "content": prompt.build(await accounts.get_profile(user_id), said)},
                   *history, user_message]
        usage = {"prompt_tokens": 0, "completion_tokens": 0}
        try:
            token = await accounts.genie_token(user_id, session_id)
            async with (httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=30) as http,
                        streamable_http_client(config.MCP_URL, http_client=http) as streams,
                        ClientSession(streams[0], streams[1]) as tools):
                await tools.initialize()
                async for event in _rounds(user_id, session_id, history, gate, tools, usage):
                    yield event
        except Exception as error:  # the model or MCP failed: stop cleanly, whatever it was
            log.exception("Genie's turn failed")
            sorry = SORRY_ORDERED if gate.ordered else SORRY
            await _save(session_id, [{"role": "assistant", "content": sorry}], None)
            yield {"type": "error", "text": sorry, "detail": str(_cause(error)) if isinstance(
                _cause(error), llm.LLMError) else type(_cause(error)).__name__}
        yield {"type": "done", "usage": usage}


def _cause(error: BaseException) -> BaseException:
    while isinstance(error, BaseExceptionGroup):
        error = error.exceptions[0]
    return error


async def _rounds(user_id, session_id, history, gate, tools, usage) -> AsyncIterator[dict]:
    offered = [{"type": "function", "function": {
        "name": t.name, "description": t.description, "parameters": t.input_schema,
    }} for t in (await tools.list_tools()).tools]

    for _ in range(MAX_ROUNDS):
        async for piece in llm.stream(history, offered):
            if "text" in piece:
                yield {"type": "text", "text": piece["text"]}
        reply = piece["message"]
        for key in usage:
            usage[key] += piece["usage"].get(key) or 0
        history.append(reply)
        if not reply.get("tool_calls"):
            if not reply["content"]:
                reply["content"] = TOO_LONG
                yield {"type": "text", "text": TOO_LONG}
            await _save(session_id, [reply], gate.next_pending)
            return

        done = [reply]
        for call in reply["tool_calls"]:
            name, arguments = call["function"]["name"], _arguments(call)
            if arguments is None:
                call["function"]["arguments"] = "{}"  # some providers refuse a history with broken JSON
            shown = {k: v for k, v in (arguments or {}).items() if k != "confirmation_id"}
            yield {"type": "tool", "id": call["id"], "name": name, "arguments": shown}
            result = await _use(user_id, session_id, gate, tools, name, arguments)
            gate.saw(name, result)
            done.append({"role": "tool", "tool_call_id": call["id"],
                         "content": json.dumps(result, ensure_ascii=False)})
            yield {"type": "result", "id": call["id"], "name": name, "result": _for_browser(result)}
        history += done[1:]
        await _save(session_id, done, gate.next_pending)  # together, so history is never half a round

    await _save(session_id, [{"role": "assistant", "content": TOO_LONG}], gate.next_pending)
    yield {"type": "text", "text": TOO_LONG}


async def _use(user_id, session_id, gate, tools, name: str, arguments: dict | None) -> dict:
    if arguments is None:
        return {"ok": False, "code": "INVALID_INPUT", "message": "The arguments were not valid JSON."}
    started = time.perf_counter()
    if reason := gate.refuse(name, arguments):
        await audit.record(user_id, "genie", name, arguments, "BLOCKED_BY_GENIE",
                           round((time.perf_counter() - started) * 1000), session_id)
        return {"ok": False, "code": "BLOCKED_BY_GENIE", "message": reason}
    r = await tools.call_tool(name, arguments)
    text = r.content[0].text if r.content else ""
    try:
        return json.loads(text)  # the compact version, without empty fields
    except ValueError:
        return {"ok": False, "code": "INVALID_INPUT", "message": text[:500]}
