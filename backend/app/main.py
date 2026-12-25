"""The web server. From backend/:  uvicorn app.main:app"""
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError

from app.api.routes import router

app = FastAPI(title="Twiggy")
app.include_router(router)


@app.exception_handler(DBAPIError)
async def bad_value(request: Request, error: DBAPIError) -> JSONResponse:
    """Postgres error class 22 means the caller sent a value it can't store, such as a huge number."""
    if (getattr(error.orig, "sqlstate", None) or "").startswith("22"):
        return JSONResponse({"ok": False, "code": "INVALID_INPUT", "message": "A value is out of range."}, 422)
    raise error
