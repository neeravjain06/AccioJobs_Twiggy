"""The web server: REST under /api, MCP at /mcp. From backend/:  uvicorn app.main:app"""
import contextlib

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError

from app.api.breakit import router as break_router
from app.api.chat import router as chat_router
from app.api.groups import router as group_router
from app.api.routes import router
from app.mcp_server.server import mcp, mcp_app
from app.services import is_bad_value


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy", lifespan=lifespan)
app.include_router(router)
app.include_router(chat_router)
app.include_router(break_router)
app.include_router(group_router)


@app.exception_handler(DBAPIError)
async def bad_value(request: Request, error: DBAPIError) -> JSONResponse:
    if is_bad_value(error):
        return JSONResponse({"ok": False, "code": "INVALID_INPUT", "message": "A value is out of range."}, 422)
    raise error


app.mount("/", mcp_app)  # last, or it would swallow /api
