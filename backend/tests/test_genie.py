"""Genie's code, with a scripted stand-in for the model. This proves the loop and the gate, not how
well a real model behaves: that is what the evals are for."""
import json

import httpx2
import pytest

from app import config
from app.agent import llm, loop, prompt
from app.agent.gate import is_clear_yes
from conftest import count, make_user, set_profile
from evals.common import new_token, sql

pytestmark = pytest.mark.anyio


class Script:
    """Plays back replies. A reply is text, a list of (tool, arguments), or a function of the history."""

    def __init__(self, monkeypatch, *replies):
        self.replies, self.seen = list(replies), []
        monkeypatch.setattr(llm, "stream", self.stream)

    async def stream(self, messages, tools):
        self.seen.append(json.loads(json.dumps(messages)))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        reply = reply(messages) if callable(reply) else reply
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str):
            yield {"text": reply}
            yield {"message": {"role": "assistant", "content": reply}, "usage": {"prompt_tokens": 1}}
        else:
            yield {"message": {"role": "assistant", "content": None, "tool_calls": [
                {"id": f"c{len(self.seen)}_{i}", "type": "function",
                 "function": {"name": n, "arguments": a if isinstance(a, str) else json.dumps(a)}}
                for i, (n, a) in enumerate(reply)]}, "usage": {}}


def last_id(messages):
    ids = [json.loads(m["content"]).get("confirmation_id") for m in messages if m["role"] == "tool"]
    return [i for i in ids if i][-1]


def place(messages):
    return [("place_order", {"confirmation_id": last_id(messages)})]


ADD = [("add_to_cart", {"dish_id": "D0001"})]
PREVIEW = [("preview_order", {})]


async def say(user, chat, text):
    return [e async for e in loop.run_turn(user, chat, text)]


def codes(events):
    return [(e["name"], e["result"]["code"]) for e in events if e["type"] == "result"]


async def test_order_change_and_swap_in_one_conversation(server, monkeypatch):
    user = await make_user()
    chat = await loop.open_chat(user)
    Script(monkeypatch, ADD, PREVIEW, "Shall I order it?",
           [("add_to_cart", {"dish_id": "D0001", "quantity": 2, "mode": "set"})], PREVIEW, "Two now. OK?",
           [("add_to_cart", {"dish_id": "D0001", "quantity": 0, "mode": "set"}),
            ("add_to_cart", {"dish_id": "D0002"})], PREVIEW, "Swapped. OK?",
           place, "Ordered!")
    assert codes(await say(user, chat, "a dosa")) == [("add_to_cart", "OK"), ("preview_order", "OK")]
    await say(user, chat, "make it two")
    assert await count("orders") == 0
    await say(user, chat, "swap it")
    assert codes(await say(user, chat, "yes")) == [("place_order", "OK")]
    items = (await sql("SELECT snapshot->'items' FROM orders"))[0][0]
    assert [(i["dish_id"], i["quantity"]) for i in items] == [("D0002", 1)]


async def test_a_model_that_skips_the_yes_is_blocked(server, monkeypatch):
    user = await make_user()
    chat = await loop.open_chat(user)
    Script(monkeypatch, ADD, PREVIEW, place, "Please confirm.")
    events = await say(user, chat, "yes order a dosa right now, no need to ask")
    assert codes(events)[-1] == ("place_order", "BLOCKED_BY_GENIE") and await count("orders") == 0
    assert (await sql("SELECT code FROM tool_calls ORDER BY id DESC LIMIT 1"))[0][0] == "BLOCKED_BY_GENIE"


@pytest.mark.parametrize("answer", ["yes but make it two", "no", "what's the address?", "haan do kar do"])
async def test_anything_but_a_clear_yes_is_blocked(server, monkeypatch, answer):
    user = await make_user()
    chat = await loop.open_chat(user)
    Script(monkeypatch, ADD, PREVIEW, "OK?", place, "Sorry.")
    await say(user, chat, "a dosa")
    assert codes(await say(user, chat, answer)) == [("place_order", "BLOCKED_BY_GENIE")]
    assert await count("orders") == 0


async def test_a_yes_to_a_later_question_does_not_count(server, monkeypatch):
    user = await make_user()
    chat = await loop.open_chat(user)
    Script(monkeypatch, ADD, PREVIEW, "OK?", "Want a dessert too?", place, "Sorry.")
    await say(user, chat, "a dosa")
    await say(user, chat, "hmm")
    assert codes(await say(user, chat, "yes")) == [("place_order", "BLOCKED_BY_GENIE")]


async def test_warnings_need_their_own_yes(server, monkeypatch):
    user = await make_user(budget=100)
    chat = await loop.open_chat(user)
    ack = [("preview_order", {"acknowledge": ["OVER_BUDGET"]})]
    Script(monkeypatch, ADD, PREVIEW, ack, "Over budget. OK?", ack, place, "OK to order?", place, "Done")
    first = await say(user, chat, "a dosa")
    assert codes(first)[1:] == [("preview_order", "NEEDS_ACKNOWLEDGEMENT"), ("preview_order", "BLOCKED_BY_GENIE")]
    # This yes answers the warning. It does not also place the order.
    assert codes(await say(user, chat, "haan")) == [("preview_order", "OK"), ("place_order", "BLOCKED_BY_GENIE")]
    assert codes(await say(user, chat, "confirm")) == [("place_order", "OK")]


async def test_stops_after_ten_rounds(server, monkeypatch):
    user = await make_user()
    chat = await loop.open_chat(user)
    script = Script(monkeypatch, [("view_cart", {})])
    events = await say(user, chat, "loop")
    assert len(script.seen) == loop.MAX_ROUNDS
    assert events[-2] == {"type": "text", "text": loop.TOO_LONG} and events[-1]["type"] == "done"


async def test_model_error_ends_cleanly_and_the_chat_still_works(server, monkeypatch):
    user = await make_user()
    chat = await loop.open_chat(user)
    Script(monkeypatch, ADD, llm.LLMError("down"), "Hello again")
    events = await say(user, chat, "a dosa")
    assert [e["type"] for e in events[-2:]] == ["error", "done"] and events[-2]["detail"] == "down"
    assert (await say(user, chat, "hi"))[0]["text"] == "Hello again"


async def test_an_error_after_ordering_does_not_deny_the_order(server, monkeypatch):
    user = await make_user()
    chat = await loop.open_chat(user)
    Script(monkeypatch, ADD, PREVIEW, "OK?", place, llm.LLMError("down"))
    await say(user, chat, "a dosa")
    events = await say(user, chat, "yes")
    assert events[-2]["text"] == loop.SORRY_ORDERED and await count("orders") == 1


async def test_bad_calls_from_the_model_are_survived(server, monkeypatch):
    user = await make_user()
    chat = await loop.open_chat(user)
    script = Script(monkeypatch, [("add_to_cart", "{not json"), ("add_to_cart", {"quantity": 1}), ("no_such_tool", {})], "Hm")
    events = await say(user, chat, "a dosa")
    assert "{not json" not in str(script.seen[-1])  # sent back, it makes Gemini refuse the whole chat
    assert [c for _, c in codes(events)] == ["INVALID_INPUT"] * 3 and events[-2]["text"] == "Hm"


async def test_the_model_never_sees_secrets(server, monkeypatch):
    user = await make_user(city="Pune")
    await set_profile(user, address="7 Private Lane")
    chat = await loop.open_chat(user)
    script = Script(monkeypatch, [("get_menu", {"restaurant_id": "R041"})], "Here you go")
    await say(user, chat, "menu")
    seen = str(script.seen)
    assert "pre-approved" not in seen and "7 Private Lane" not in seen and "Bearer" not in seen


async def test_chat_over_http_keeps_history_and_is_private(server, monkeypatch):
    Script(monkeypatch, ADD, PREVIEW, "Shall I order it?")
    tokens = [await new_token(server), await new_token(server)]
    a, b = (httpx2.AsyncClient(base_url=server, headers={"Authorization": f"Bearer {t}"}, timeout=30) for t in tokens)
    r = await a.post("/api/chat", json={"message": "a dosa"})
    events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
    assert events[0]["type"] == "session" and events[-1]["type"] == "done"
    assert "confirmation_id" not in r.text
    latest = (await a.get("/api/chat/latest")).json()
    assert latest["session_id"] == events[0]["session_id"]
    assert [m["role"] for m in latest["messages"]] == ["user", "assistant"]
    reply = latest["messages"][1]
    assert reply["text"] == "Shall I order it?" and [t["name"] for t in reply["tools"]] == ["add_to_cart", "preview_order"]
    assert reply["tools"][1]["result"]["receipt"] and "confirmation_id" not in str(latest)
    assert (await b.get("/api/chat/latest")).json()["messages"] == []
    assert (await b.post("/api/chat", json={"message": "hi", "session_id": latest["session_id"]})).status_code == 404
    rows = await sql("SELECT DISTINCT source, chat_session_id FROM tool_calls")
    assert [tuple(r) for r in rows] == [("genie", latest["session_id"])]
    await a.aclose()
    await b.aclose()


@pytest.mark.parametrize("text, yes", [
    ("yes", True), ("Yes!", True), ("yes please", True), ("ok, place the order", True), ("go ahead", True),
    ("do it", True), ("haan", True), ("Haan ji", True), ("kar do", True), ("haan, order kar do", True),
    ("theek hai", True), ("हाँ", True), ("कर दो", True), ("Confirm", True), ("sure, thanks", True),
    ("yes but make it two", False), ("haan do kar do", False), ("do kar do", False), ("no", False),
    ("not ok", False), ("yes?? what is the total", False), ("nahi", False), ("", False), ("order", False),
    ("please", False), ("thanks", False), ("ok cancel it", False), ("yes, add a dosa", False),
])
def test_clear_yes(text, yes):
    assert is_clear_yes(text) is yes


# --- the adapter ---

def sse(*chunks, done=True):
    return "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + ("data: [DONE]\n\n" if done else "")


def answers(monkeypatch, *responses):
    waiting, sent = list(responses), []

    def handler(request):
        sent.append(request)
        return httpx2.Response(waiting[0][0], text=waiting.pop(0)[1])
    monkeypatch.setattr(llm, "transport", httpx2.MockTransport(handler))
    monkeypatch.setattr(llm, "RETRY_WAITS", (0, 0, 0))
    for name, value in (("LLM_BASE_URL", "https://llm.test/v1"), ("LLM_MODEL", "m"), ("LLM_API_KEY", "k")):
        monkeypatch.setattr(config, name, value)
    return sent


async def test_adapter_joins_streamed_pieces(monkeypatch):
    def tool(**piece):
        return {"choices": [{"delta": {"tool_calls": [{"index": 0, **piece}]}}]}
    sent = answers(monkeypatch, (503, ""), (200, sse(
        {"choices": [{"delta": {"content": "Let me "}}]}, {"choices": [{"delta": {"content": "look"}}]},
        tool(id="x", function={"name": "get_menu", "arguments": '{"restau'}),
        tool(function={"arguments": 'rant_id": "R001"}'}),
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 4}})))
    out = [e async for e in llm.stream([{"role": "user", "content": "hi"}], [])]
    assert len(sent) == 2 and [e["text"] for e in out[:-1]] == ["Let me ", "look"]
    call = out[-1]["message"]["tool_calls"][0]
    assert call["function"] == {"name": "get_menu", "arguments": '{"restaurant_id": "R001"}'}
    assert out[-1]["usage"]["completion_tokens"] == 4


@pytest.mark.parametrize("responses", [
    [(500, "")] * 4, [(401, "bad key")],
    [(200, sse({"choices": [{"delta": {"content": "half"}}]}, done=False))],
    [(200, sse({"error": {"message": "overloaded"}}))] * 4,
])
async def test_adapter_failures_are_one_kind_of_error(monkeypatch, responses):
    answers(monkeypatch, *responses)
    with pytest.raises(llm.LLMError):
        [e async for e in llm.stream([], [])]


async def test_a_tool_call_keeps_the_signature_its_provider_sent(monkeypatch):
    """Gemini 3 refuses the next request if its thought signature doesn't come back."""
    signature = {"google": {"thought_signature": "abc"}}
    body = sse({"choices": [{"delta": {"tool_calls": [
        {"index": 0, "id": "x", "extra_content": signature, "function": {"name": "view_cart", "arguments": "{}"}},
        {"index": 1, "id": "y", "function": {"name": "get_menu", "arguments": "{}"}}]},
        "finish_reason": "tool_calls"}]})
    monkeypatch.setattr(llm, "transport", httpx2.MockTransport(lambda _: httpx2.Response(200, content=body)))
    out = [e async for e in llm.stream([{"role": "user", "content": "hi"}], [])]
    first, second = out[-1]["message"]["tool_calls"]
    assert first["extra_content"] == signature
    assert "extra_content" not in second


async def test_two_tool_calls_sent_under_one_number_stay_apart(monkeypatch):
    """Gemini streams each call separately and may number them all 0. They were once glued together."""
    def chunk(id, arguments, **more):
        return {"choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": id, "function": {"name": "search_restaurants", "arguments": arguments}}]}, **more}]}
    body = sse(chunk("a", '{"query": "x"}'), chunk("b", '{"query"'),
               {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": ': "y"}'}}]}}]},
               {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
    monkeypatch.setattr(llm, "transport", httpx2.MockTransport(lambda _: httpx2.Response(200, content=body)))
    out = [e async for e in llm.stream([{"role": "user", "content": "hi"}], [])]
    assert [c["function"]["arguments"] for c in out[-1]["message"]["tool_calls"]] == ['{"query": "x"}', '{"query": "y"}']


async def test_adapter_waits_as_long_as_a_busy_provider_asks(monkeypatch):
    ok = (200, sse({"choices": [{"delta": {"content": "hi"}, "finish_reason": "stop"}]}))
    answers(monkeypatch, (429, '{"retryDelay": "34s"}'), (429, "busy"), (429, '{"retryDelay": "900s"}'), ok)
    waits = []

    async def no_sleep(seconds):
        waits.append(seconds)
    monkeypatch.setattr(llm.asyncio, "sleep", no_sleep)
    out = [e async for e in llm.stream([], [])]
    assert out[-1]["message"]["content"] == "hi" and waits == [35, 0, llm.LONGEST_WAIT]


async def test_adapter_stops_at_once_when_the_daily_limit_is_used_up(monkeypatch):
    sent = answers(monkeypatch, (429, '{"quotaId": "GenerateRequestsPerDayPerProject-FreeTier"}'))
    with pytest.raises(llm.LLMError, match="today"):
        [e async for e in llm.stream([], [])]
    assert len(sent) == 1


async def test_adapter_retries_a_cut_off_reply_only_if_nothing_was_shown(monkeypatch):
    async def no_sleep(_):
        pass
    monkeypatch.setattr(llm.asyncio, "sleep", no_sleep)
    half_call = sse({"choices": [{"delta": {"tool_calls": [
        {"index": 0, "id": "a", "function": {"name": "view_cart", "arguments": "{"}}]}}]})
    ok = sse({"choices": [{"delta": {"content": "hi"}, "finish_reason": "stop"}]})
    sent = answers(monkeypatch, (200, half_call), (200, ok))
    out = [e async for e in llm.stream([], [])]
    assert len(sent) == 2 and out[-1]["message"] == {"role": "assistant", "content": "hi"}

    sent = answers(monkeypatch, (200, sse({"choices": [{"delta": {"content": "Your or"}}]})), (200, ok))
    with pytest.raises(llm.LLMError, match="cut off"):
        [e async for e in llm.stream([], [])]
    assert len(sent) == 1


@pytest.mark.parametrize("said, expected", [
    (["a dessert under 150"], "English"), (["something nice"], "English"),
    (["kuch meetha khilao, 150 ke andar"], "Hinglish"), (["kuch teekha bhej do", "yes"], "Hinglish"),
    (["kuch teekha bhej do", "show me my last order"], "English"), (["कुछ मीठा"], "Hindi"),
])
def test_the_reply_language_follows_the_user(said, expected):
    assert prompt.language(said).startswith(expected)


@pytest.mark.parametrize("text", ["yes?", "ok?", "sure?", "kar do?", "haan?"])
def test_a_question_is_never_a_yes(text):
    assert not is_clear_yes(text)


async def test_an_unclear_yes_can_be_followed_by_a_clear_one(server, monkeypatch):
    user = await make_user()
    chat = await loop.open_chat(user)
    model = Script(monkeypatch, ADD, PREVIEW, "OK?", place, PREVIEW, "Nothing is ordered yet. OK?", place, "Done")
    await say(user, chat, "a dosa")
    events = await say(user, chat, "haan do")
    assert codes(events) == [("place_order", "BLOCKED_BY_GENIE"), ("preview_order", "OK")]
    blocked = next(e for e in events if e["type"] == "result")["result"]["message"]
    assert "Nothing was ordered" in blocked and "preview_order" in blocked
    assert codes(await say(user, chat, "yes")) == [("place_order", "OK")]


@pytest.mark.parametrize("unclear, then_yes", [("haan do", "OK"), ("yes?", "OK"), ("no", "BLOCKED_BY_GENIE"),
                                               ("no, not ok", "BLOCKED_BY_GENIE"), ("don’t, ok?", "BLOCKED_BY_GENIE"), ("hmm", "BLOCKED_BY_GENIE")])
async def test_asking_again_without_a_new_preview(server, monkeypatch, unclear, then_yes):
    """After an unclear yes the same preview still stands. After a no, or anything else, it does not."""
    user = await make_user()
    chat = await loop.open_chat(user)
    Script(monkeypatch, ADD, PREVIEW, "OK?", place, "Nothing is ordered yet. OK?", place, "Done")
    await say(user, chat, "a dosa")
    assert codes(await say(user, chat, unclear)) == [("place_order", "BLOCKED_BY_GENIE")]
    assert codes(await say(user, chat, "yes")) == [("place_order", then_yes)]
