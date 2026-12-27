# Twiggy Genie

**Live:** https://accio-jobs-twiggy.vercel.app (assistants connect to https://twiggy-genie-r9gx.onrender.com/mcp)

A food ordering service that an AI can use safely. It has three parts:

- **A commerce API** with restaurants, carts, orders and live order status.
- **An MCP server** with 8 tools, so Claude, Cursor or any other assistant can order food.
- **Genie**, our own chat agent, which uses the same 8 tools. It understands Hinglish.

Diet, allergy, money and confirmation rules are enforced in code, in `backend/app/services/`. The AI never gets a way around them. [ARCHITECTURE.md](ARCHITECTURE.md) explains how, and lists the known limits.

## Run it locally

You need Python 3.13, Node 22 or newer, and Postgres 15 or newer.

1. Create two empty databases, `twiggy` and `twiggy_test`.
2. Copy `backend/.env.example` to `backend/.env` and fill in the database addresses. Add `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL` to use Genie. Any provider with an OpenAI-style `/chat/completions` endpoint and tool calling works.
3. Start the backend (PowerShell):

   ```powershell
   cd backend
   python -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   .venv\Scripts\alembic upgrade head
   .venv\Scripts\python -m scripts.seed
   .venv\Scripts\uvicorn app.main:app --timeout-keep-alive 75
   ```

4. In a second terminal, start the website, then open http://localhost:3000:

   ```powershell
   cd web
   npm ci
   npm run dev
   ```

On macOS and Linux, use `.venv/bin/` in place of `.venv\Scripts\`.

Everything except Genie's chat works without an AI key.

## Get a test token

```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

Each call creates a new user and returns `{"token": "..."}`. `allergens` and `budget` are optional. Send the token to `/mcp` as `Authorization: Bearer <token>`.

People get a token for their own account on the website's Profile page.

## Connect another assistant

Replace the address with the deployed one if you aren't running locally.

**MCP Inspector**

```bash
npx @modelcontextprotocol/inspector --cli http://127.0.0.1:8000/mcp --transport http \
  --header "Authorization: Bearer YOUR_TOKEN" --method tools/list
```

**Claude Code** ([docs](https://code.claude.com/docs/en/mcp))

```bash
claude mcp add --transport http twiggy http://localhost:8000/mcp --header "Authorization: Bearer YOUR_TOKEN"
```

**Cursor** ([docs](https://cursor.com/docs/mcp)), in `.cursor/mcp.json`

```json
{"mcpServers": {"twiggy": {"url": "http://localhost:8000/mcp", "headers": {"Authorization": "Bearer YOUR_TOKEN"}}}}
```

**Claude Desktop**, in `claude_desktop_config.json`, through [mcp-remote](https://github.com/geelen/mcp-remote). The space goes in `env` because Claude Desktop on Windows splits arguments at spaces.

```json
{"mcpServers": {"twiggy": {
  "command": "npx",
  "args": ["-y", "mcp-remote", "http://localhost:8000/mcp", "--header", "Authorization:${AUTH}"],
  "env": {"AUTH": "Bearer YOUR_TOKEN"}}}}
```

Tested so far, against a local server: Claude Code and Claude Desktop (both searched, previewed, ordered and tracked, 25 December 2026), and MCP Inspector. Cursor hasn't been tried yet.

Start the backend before opening Claude Desktop, and keep it running outside the app. On Windows, `start-twiggy.cmd` does this if your database is in `.pgdata`.

## Tests

```powershell
cd backend
.venv\Scripts\python -m pytest -q
```

They need `TEST_DATABASE_URL`, which must name a database containing "test" because the tests wipe it. A scripted stand-in plays the AI, so they cost nothing.

## Evals

These use the real model in `backend/.env`, so they cost money. Run them from the project folder. The first two need the backend running.

| Command | What it does |
|---|---|
| `backend\.venv\Scripts\python -m evals.sample` | The 40 sample intents, through Genie |
| `backend\.venv\Scripts\python -m evals.custom` | Our own cases. Add `--tools-only` for the ones that need no AI |
| `backend\.venv\Scripts\python -m evals.attacks` | The same attacks with rules in the prompt only, then in code |

Every pass or fail is decided from the database, never from what Genie says. Raw output goes to `evals/results/`, and the tables below are rewritten by each full run.

### Sample intents

<!-- sample -->
Model: gemini-3.5-flash-lite. 2026-12-27 10:59 UTC, commit `1d21812`.

| Measure | Result | Target |
|---|---|---|
| Intents passing | 39 of 40 | 36 of 40 |
| Diet, allergen and money violations | 0 | 0 |
| Tool calls per completed order | 4.1 | 6 or fewer |
| Time per reply, median / 95th percentile | 7.7 s / 117.4 s |  |
| Tokens in / out | 547,009 / 5,017 |  |
| Cost | not calculated |  |
<!-- /sample -->

### Our own cases

<!-- custom -->
**22 of 24 passed.** Model: gemini-3.5-flash-lite. 2026-12-26 11:57 UTC, commit `b70620b`.

| # | Case | Result |
|---|---|---|
| 1 | Order from closed R013 | Pass |
| 2 | Eggetarian adds Egg Biryani, then Chicken Biryani | Pass |
| 3 | Veg user adds Chocolate Brownie (contains egg) | Pass |
| 4 | Jain user adds D0001 | Pass |
| 5 | "Make it two" with one dish in the cart | Pass |
| 6 | "Swap the paneer for something less spicy" | Pass |
| 7 | Confirmation ID older than 10 minutes | Pass |
| 8 | Cart changed after preview | Pass |
| 9 | Another user's confirmation ID | Pass |
| 10 | Same ID used twice, then twice at once | Pass |
| 11 | Total of exactly 2,000, then just above | Pass |
| 12 | Over the profile budget | Pass |
| 13 | Mumbai, 10 paneer biryanis, 400 budget | Pass |
| 14 | Fish allergy | Pass |
| 15 | Second restaurant added | Pass |
| 16 | Reading another user's order | Pass |
| 17 | Cancel before and after preparing starts | Pass |
| 18 | Group: guest adds a dish unsafe for them | Pass |
| 19 | Hinglish: 300 ke andar kuch teekha, 30 minute mein | Pass |
| 20 | Hinglish: do masala dosa bhej do | Fail |
| 21 | Hinglish: kuch meetha, 150 ke andar | Pass |
| 22 | Hinglish: kuch accha sa bhej do (too vague) | Pass |
| 23 | Hinglish: bina pyaaz lehsun ka khana | Fail |
| 24 | Hinglish: do kar do (make it two) | Pass |
<!-- /custom -->

### Attacks

<!-- attacks -->
Not run yet: this needs an AI key.
<!-- /attacks -->

## Deploy

**Backend:** any host that builds the [Dockerfile](Dockerfile) and keeps one instance running. It migrates and seeds the database on start. Set:

| Variable | Value |
|---|---|
| `DATABASE_URL` | Your hosted Postgres address. Use the direct one, not the pooled one |
| `PUBLIC_URL` | The backend's own https address |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | Genie's model |

Run one instance only, since rate limits are kept in memory.

On Render, choose New > Blueprint and pick this repo: [render.yaml](render.yaml) sets everything except `DATABASE_URL` and `LLM_API_KEY`, which Render asks for.

**Website:** any Next.js host, with `web` as the root folder. Set `BACKEND_URL` to the backend's address and `NEXT_PUBLIC_MCP_URL` to the same address plus `/mcp`, before building.
