# The backend: REST API, MCP server and Genie in one process.
FROM python:3.13-slim
WORKDIR /srv
COPY backend/requirements.txt backend/
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY data data
COPY backend backend
WORKDIR /srv/backend
ENV APP_ENV=production PORT=8000
# One worker only: rate limits and chat locks live in memory.
CMD alembic upgrade head && python -m scripts.seed && exec uvicorn app.main:app --host 0.0.0.0 --port $PORT --timeout-keep-alive 75 --proxy-headers --forwarded-allow-ips '*'
