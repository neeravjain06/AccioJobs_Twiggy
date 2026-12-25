"""Chat with Genie. Replies stream as server-sent events."""
import json
from typing import Annotated

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, StringConstraints

from app.agent import loop
from app.api.deps import CHAT_PER_MINUTE, AnyUser, rate_limit

router = APIRouter(prefix="/api/chat")


class ChatIn(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000,
                                              pattern=r"^[^\x00]*$")]
    session_id: str | None = None


@router.post("", dependencies=[rate_limit("chat", CHAT_PER_MINUTE)])
async def chat(user: AnyUser, body: ChatIn) -> StreamingResponse:
    session_id = await loop.open_chat(user, body.session_id)
    if session_id is None:
        raise HTTPException(404, "No such chat.")

    async def events():
        yield f"data: {json.dumps({'type': 'session', 'session_id': session_id})}\n\n"
        async for event in loop.run_turn(user, session_id, body.message):
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/latest")
async def latest(user: AnyUser) -> dict:
    """The newest chat, so that refreshing the page keeps the conversation."""
    session_id = await loop.latest_chat(user)
    return {"session_id": session_id, "messages": await loop.transcript(session_id) if session_id else []}
