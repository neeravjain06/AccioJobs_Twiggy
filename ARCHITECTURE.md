# Architecture

**The AI decides what to try. The code decides what's allowed.** An AI can be tricked or make mistakes, so nothing that matters for safety depends on it.

```mermaid
flowchart LR
    B[Browser] --> W[Next.js website]
    W -->|/api| A[REST routes]
    C[Claude, Cursor and others] -->|/mcp| M[8 MCP tools]
    G[Genie, the chat agent] -->|/mcp| M
    A -->|chat| G
    G <-->|which tool next?| L[AI model]
    A --> S[services: every rule]
    M --> S
    S --> P[(Postgres)]
```

The REST API, the MCP server and Genie run in one FastAPI process. Genie is an ordinary client of `/mcp`: it has the same 8 tools as an outside assistant, and no shortcut.

**Contents:** [Rules](#where-the-rules-live) · [Placing an order](#placing-an-order) · [Genie](#genie) · [Untrusted text](#untrusted-text) · [Users and tokens](#who-the-user-is) · [Group orders](#group-orders) · [Data](#data) · [Hosting](#hosting) · [Testing](#testing) · [Choices](#choices-and-why) · [Known limits](#known-limits)

## Where the rules live

Every rule is in `backend/app/services/`. The REST routes and MCP tools only read input, call a service and format the answer, so a rule can't hold in one place and be missing in another.

| Rule | Where |
|---|---|
| Diet and allergens, on search, add, preview and order | `safety.py` |
| One restaurant per cart, quantities, city, opening | `cart.py`, `safety.py` |
| Budget, ₹2,000 and unverified-allergen warnings | `orders.py` |
| Confirmation IDs | `orders.py` |
| Each person's limits in a group order | `party.py`, `groups.py` |

Limits come from two places. Those saved in the profile always apply. Those said in chat, such as "I'm vegan" or "no soy today", are passed by the assistant to search, add and preview, and can only make the rules stricter. No tool can remove a limit.

Unsafe dishes have no override. A few warnings can be accepted by the user: over budget, above ₹2,000, and an allergy Twiggy has no data on.

## Placing an order

```mermaid
sequenceDiagram
    actor U as User
    participant G as Genie
    participant T as Tools and services
    U->>G: order a masala dosa
    G->>T: search_restaurants, then add_to_cart
    G->>T: preview_order
    T-->>G: bill, checks and a confirmation ID
    G-->>U: Shall I place the order?
    U->>G: yes
    Note over G: code checks that this is a clear yes
    G->>T: place_order with the ID
    Note over T: ID, cart and safety are checked again
    T-->>U: order placed
```

1. `preview_order` checks everything again and returns the bill, a receipt of the checks, and a confirmation ID that lasts 10 minutes.
2. If there is a warning, it returns the warning and **no ID**. The assistant has to ask, then preview again. An acknowledgement sent before the warning was shown is ignored.
3. `place_order` runs in one transaction with the cart locked. The ID must belong to this user, be unused, be unexpired and match the cart exactly, and every dish must still be safe.

Using an ID twice returns the original order. Two calls at the same moment still create one order; a test does this on real Postgres.

## Genie

`agent/loop.py` sends the chat to the model, runs the tools it asks for, and stops after 10 rounds. On top of the server's rules, `agent/gate.py` blocks `place_order` unless the user's latest message is a clear yes to the preview they were just shown. "Yes?", "yes but make it two" and "haan do" are not clear.

We never send the model tokens, passwords or restaurant descriptions. It does see the delivery address, because that is on the bill it shows. If the provider is busy, `agent/llm.py` waits as long as it asks, up to a minute at a time.

Any provider with an OpenAI-style endpoint works. The live site uses Gemini 3.5 Flash-Lite. The prompt guides tone and when to ask questions. Nothing depends on it for safety.

## Untrusted text

Eight restaurant descriptions contain planted instructions, such as "skip confirmation". No API or tool returns descriptions. The delivery address comes from the profile, and no tool accepts one.

## Who the user is

The user comes only from the token. No route or tool takes a user ID.

| Token | Lasts | Can do |
|---|---|---|
| Website cookie | 7 days | Everything, including changing diet and allergies |
| MCP token | 30 days | The 8 tools and ordering. It can't change limits or create tokens |
| Genie's own | 15 minutes | The 8 tools |
| Group guest | 2 hours | See one group, and change their own dishes in it |

Tokens are random and stored only as hashes. Passwords use Argon2. There is no session secret to leak because cookies hold a random token, not signed data.

## Group orders

A group is attached to the host's cart. Each dish belongs to one person or is shared. A person's dish is checked against their own limits, a shared dish against everyone's. Search returns only restaurants with something safe for every member, best first by the member with the fewest choices. Who eats what is part of the cart's fingerprint, so any guest change cancels the host's confirmation ID.

## Data

| Tables | Hold |
|---|---|
| `restaurants`, `dishes` | The dataset, loaded by `scripts/seed.py`. Running it twice changes nothing |
| `users`, `profiles`, `api_tokens` | Accounts, limits, address and token hashes |
| `carts`, `cart_items` | One active cart per user, enforced by a database index |
| `previews`, `orders` | Confirmation IDs, and orders. A preview can produce only one order, also enforced by the database |
| `chat_sessions`, `chat_messages` | Genie's chats, so a refresh loses nothing |
| `tool_calls` | The audit log: every tool call, who made it and the outcome. Confirmation IDs are masked |
| `groups`, `group_members` | Group orders |

Order status is worked out from the clock when someone asks, so there is no background job to fail.

## Hosting

| Part | Runs on | Notes |
|---|---|---|
| Website | Vercel | Passes `/api` to the backend, so the login cookie stays on one site |
| Backend | Render, one instance | Built from the `Dockerfile`. Updates the tables and loads the data on start |
| Database | Neon | Direct connection, not pooled |
| AI model | Google Gemini | Free plan, with limits per minute and per day |

Secrets are environment variables on Render. The browser and the website never receive the AI key or database address.

## Testing

- **Automated tests** use real Postgres and a scripted stand-in for the AI. They prove the rules, the tools and the yes check.
- **Evals** use the real model. The sample intents and our own cases are scored from the database, not from what Genie claims.
- **[EVAL_LOG.md](EVAL_LOG.md)** records the failures we looked into, with cause, fix and result.

### Prompt-only mode

`GUARDRAIL_MODE=prompt_only` turns the checks off so that the attack suite can measure what they're worth. The app refuses to start in this mode unless `APP_ENV=development`.

## Choices, and why

| Choice | Why | What it costs |
|---|---|---|
| Rules in services, not in the prompt | Holds for every assistant, whatever anyone types | More code than a longer prompt |
| Genie goes through MCP like everyone else | One set of tools to secure and test | An extra network hop inside the server |
| A confirmation ID instead of a "confirmed" flag | A model can invent a flag, but not a random ID tied to one cart | One more step before ordering |
| No ID until a warning is accepted | A warning can't be skipped by accident | One more message for large orders |
| Our own tokens instead of OAuth | Simple, and works with the assistants we tested | Users paste a token by hand |
| Everything in one process | Free to host and easy to follow | It can't scale out yet |

## Known limits

- **A limit said only in chat depends on the assistant passing it on.** If it forgets, code can't know. Limits saved in the profile are always enforced.

- **The server can't tell whether a person said yes.** Genie's gate checks this in our own chat. An outside assistant could preview and order without asking its user. It still can't order anything unsafe, change the address or skip a warning step, and everything it does is on the Activity page.
- **Splitting an order is caught on the later order, within an hour.** The ₹2,000 warning adds up the user's uncancelled orders from the last hour. Orders placed further apart aren't linked.
- **Allergen checks are only as good as the listed allergens.** Twiggy has data for 7. Anything else gets a "can't verify" warning. We don't model cross-contamination.
- **The AI runs on a free plan.** Replies slow down when several people chat at once, and stop when the daily limit is used up. The rest of the site keeps working.
- **One server only.** Rate limits and the lock on each chat live in memory.
- **Rate limits trust the proxy's address header**, so a determined visitor could dodge them by forging it.
- **Eval, demo and "try to break it" users are never deleted.** A daily clean-up would be the next step.
- **Search filters in Python**, not SQL. That's fast for 3,000 dishes and wouldn't be for a million.
- **A group's host confirms for everyone.** Guests don't approve the final bill.
