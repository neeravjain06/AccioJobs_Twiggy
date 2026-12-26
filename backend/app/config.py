"""Settings from environment variables, with backend/.env as a local fallback."""
import os
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_env = Path(__file__).resolve().parents[1] / ".env"
if _env.exists():
    for line in _env.read_text(encoding="utf-8-sig").splitlines():
        key, sep, value = line.partition("=")
        if sep and not key.lstrip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip())


def database_url(url: str) -> str:
    """Accept the address a hosted Postgres gives you, and turn it into the form asyncpg needs."""
    parts = urlsplit(url)
    if parts.scheme not in ("postgres", "postgresql"):
        return url
    query = {"ssl" if k == "sslmode" else k: v for k, v in parse_qsl(parts.query) if k != "channel_binding"}
    return urlunsplit(parts._replace(scheme="postgresql+asyncpg", query=urlencode(query)))


DATABASE_URL = database_url(os.environ.get("DATABASE_URL", ""))
STRICT_CITY = os.environ.get("STRICT_CITY", "true").lower() != "false"
# Render sets RENDER_EXTERNAL_URL itself.
PUBLIC_URL = (os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL")
              or "http://localhost:8000").rstrip("/")
MCP_URL = os.environ.get("MCP_URL", f"{PUBLIC_URL}/mcp")  # where Genie finds the tools
APP_ENV = os.environ.get("APP_ENV", "development")
# "prompt_only" switches the safety checks off, to measure what they are worth (PRD 11.3).
GUARDRAIL_MODE = os.environ.get("GUARDRAIL_MODE", "code")
if GUARDRAIL_MODE not in ("code", "prompt_only"):
    raise RuntimeError("GUARDRAIL_MODE must be code or prompt_only.")
PROMPT_ONLY = GUARDRAIL_MODE == "prompt_only"
if PROMPT_ONLY and APP_ENV != "development":
    raise RuntimeError("Refusing to start: prompt_only mode has no guardrails and is for local evals only.")
# Any provider with an OpenAI-style /chat/completions endpoint and tool calling.
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "").rstrip("/")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
LLM_MODEL = os.environ.get("LLM_MODEL", "")
# Host names this server answers to on /mcp. Must include the deployed host, or /mcp returns 421.
ALLOWED_HOSTS = [h.strip() for h in os.environ.get(
    "ALLOWED_HOSTS", f"localhost:*,127.0.0.1:*,{urlsplit(PUBLIC_URL).netloc}").split(",")]
SIM_SPEED = float(os.environ.get("SIM_SPEED", "1"))
if not SIM_SPEED > 0:
    raise RuntimeError("SIM_SPEED must be above 0.")
