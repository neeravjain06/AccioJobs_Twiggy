"""A record of every tool call (PRD 8.3)."""
import json

from sqlalchemy import select

from app.db.models import ToolCall
from app.db.session import Session
from app.services.results import Activity, ActivityList

SECRET = {"confirmation_id"}


async def record(user_id: int, source: str, tool: str, arguments: dict, code: str, latency_ms: int,
                 chat_session_id: str | None = None) -> None:
    masked = {k: "***" if k in SECRET else v for k, v in arguments.items() if v is not None}
    clean = json.loads(json.dumps(masked).replace("\\u0000", ""))  # Postgres can't store NUL
    async with Session.begin() as s:
        s.add(ToolCall(user_id=user_id, source=source, tool=tool, arguments=clean, code=code,
                       latency_ms=latency_ms, chat_session_id=chat_session_id))


async def recent(user_id: int, limit: int = 100) -> ActivityList:
    async with Session() as s:
        rows = await s.scalars(select(ToolCall).where(ToolCall.user_id == user_id)
                               .order_by(ToolCall.id.desc()).limit(limit))
        return ActivityList(calls=[Activity.model_validate(r) for r in rows])
