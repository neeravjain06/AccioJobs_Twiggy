"""One adapter for any model with an OpenAI-style chat endpoint. Set by LLM_* variables."""
import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator

import httpx2

from app import config

log = logging.getLogger(__name__)
RETRY_WAITS = (1, 3, 8)
LONGEST_WAIT = 60
transport = None  # tests replace this


class LLMError(Exception):
    pass


class Interrupted(LLMError):
    """The reply stopped partway."""


async def stream(messages: list[dict], tools: list[dict]) -> AsyncIterator[dict]:
    """Yield {"text": piece} as the reply arrives, then one {"message": ..., "usage": ...}."""
    if not (config.LLM_BASE_URL and config.LLM_MODEL):
        raise LLMError("LLM_BASE_URL and LLM_MODEL are not set.")
    body = {"model": config.LLM_MODEL, "messages": messages, "stream": True,
            "stream_options": {"include_usage": True}}
    if tools:
        body["tools"] = tools
    headers = {"Authorization": f"Bearer {config.LLM_API_KEY}"} if config.LLM_API_KEY else {}
    async with httpx2.AsyncClient(timeout=httpx2.Timeout(90, connect=10), transport=transport) as http:
        for wait in (*RETRY_WAITS, None):
            started = False
            try:
                async with http.stream("POST", f"{config.LLM_BASE_URL}/chat/completions",
                                       json=body, headers=headers) as response:
                    if response.status_code == 429 or response.status_code >= 500:
                        problem = f"The model returned {response.status_code}."
                        if response.status_code == 429:
                            detail = (await response.aread()).decode(errors="replace")
                            if "PerDay" in detail:  # Gemini: waiting won't help until tomorrow
                                raise LLMError("The AI's limit for today is used up.")
                            if wait is not None:
                                wait = _asked_wait(response.headers.get("retry-after"), detail, wait)
                    elif response.status_code != 200:
                        detail = (await response.aread()).decode(errors="replace")[:300]
                        raise LLMError(f"The model returned {response.status_code}: {detail}")
                    else:
                        async for event in _read(response):
                            started = True
                            yield event
                        return
            except Interrupted as error:
                if started:
                    raise
                problem = str(error)
            except httpx2.HTTPError as error:
                problem = f"The model could not be reached ({type(error).__name__}: {error})."
                if started:  # part of the reply is already on screen, so don't start again
                    raise LLMError(problem) from error
            if wait is None:
                raise LLMError(problem)
            await asyncio.sleep(wait)


def _asked_wait(header: str | None, detail: str, usual: float) -> float:
    """How long a busy provider asked us to wait: a header, or Gemini's "retryDelay": "34s"."""
    found = re.search(r"\d+", header or "") or re.search(r'(?<="retryDelay": ")\d+', detail)
    return min(max(int(found[0]) + 1, usual), LONGEST_WAIT) if found else usual


async def _read(response) -> AsyncIterator[dict]:
    text, calls, current, usage, finished, last, other = "", [], {}, {}, False, "", []
    async for line in response.aiter_lines():
        last = line or last
        if not line.startswith("data:"):
            other.append(line)  # an error can arrive as plain JSON, over several lines
            continue
        if line[5:].strip() == "[DONE]":
            continue
        try:
            chunk = json.loads(line[5:])
        except ValueError as error:
            raise LLMError("The model sent a reply that could not be read.") from error
        if chunk.get("error"):
            raise Interrupted(f"The model stopped: {str(chunk['error'])[:300]}")
        usage = chunk.get("usage") or usage
        for choice in chunk.get("choices") or []:
            finished = finished or bool(choice.get("finish_reason"))
            delta = choice.get("delta") or {}
            if delta.get("content"):
                text += delta["content"]
                yield {"text": delta["content"]}
            for position, piece in enumerate(delta.get("tool_calls") or []):
                index = piece.get("index", position)
                # A new ID means a new call, even under a used number: Gemini numbers them all 0.
                if index not in current or piece.get("id") and current[index]["id"] not in ("", piece["id"]):
                    current[index] = {"id": "", "name": "", "arguments": ""}
                    calls.append(current[index])
                call = current[index]
                function = piece.get("function") or {}
                call["id"] = piece.get("id") or call["id"]
                call["name"] = function.get("name") or call["name"]
                call["arguments"] += function.get("arguments") or ""
                if piece.get("extra_content"):  # Gemini's thought signature, which it needs back
                    call["extra"] = {"extra_content": piece["extra_content"]}
    if not finished:
        detail = "\n".join(filter(None, other)) or last
        log.warning("Reply cut off. It ended with: %s", detail[-1500:])
        if "PerDay" in detail:
            raise LLMError("The AI's limit for today is used up.")
        raise Interrupted("The model's reply was cut off.")
    message = {"role": "assistant", "content": text or None}
    if calls:
        message["tool_calls"] = [
            {"id": c["id"] or f"call_{i}", "type": "function",
             "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}, **c.get("extra", {})}
            for i, c in enumerate(calls)]
    yield {"message": message, "usage": usage}
