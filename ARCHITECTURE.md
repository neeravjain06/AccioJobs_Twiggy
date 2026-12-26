# Architecture

```
Browser ── Next.js site ── /api ──┐
                                  ├── services/ ── Postgres
Claude, Cursor… ───────── /mcp ───┤   (all rules)
                                  │
Genie (chat agent) ────── /mcp ───┘
```

The API, the MCP server and Genie run in one FastAPI process. Genie is an ordinary client of `/mcp`: it has the same 8 tools as an outside assistant, and no shortcut.

## Where the rules live

Every rule is in `backend/app/services/`. The REST routes and MCP tools only read input, call a service and format the answer, so a rule can't hold in one place and be missing in another.

| Rule | Where |
|---|---|
| Diet and allergens, on search, add, preview and order | `safety.py` |
| One restaurant per cart, quantities, city, opening | `cart.py`, `safety.py` |
| Budget, ₹2,000 and unverified-allergen warnings | `orders.py` |
| Confirmation IDs | `orders.py` |
| Each person's limits in a group order | `party.py`, `groups.py` |

## Placing an order

1. `preview_order` checks everything again and returns the bill, a receipt of the checks, and a confirmation ID that lasts 10 minutes.
2. If there is a warning, it returns the warning and **no ID**. The assistant has to ask, then preview again. An acknowledgement sent before the warning was shown is ignored.
3. `place_order` runs in one transaction with the cart locked. The ID must belong to this user, be unused, be unexpired and match the cart exactly, and every dish must still be safe.

Using an ID twice returns the original order. Two calls at the same moment still create one order; a test does this on real Postgres.

## Genie

`agent/loop.py` sends the chat to the model, runs the tools it asks for, and stops after 10 rounds. On top of the server's rules, `agent/gate.py` blocks `place_order` unless the user's latest message is a clear yes to the preview they were just shown.

Any provider with an OpenAI-style endpoint works. The prompt guides tone and when to ask questions. Nothing depends on it for safety.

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

## Prompt-only mode

`GUARDRAIL_MODE=prompt_only` turns the checks off so that the attack suite can measure what they're worth. The app refuses to start in this mode unless `APP_ENV=development`.

## Known limits

- **The server can't tell whether a person said yes.** Genie's gate checks this in our own chat. An outside assistant could preview and order without asking its user. It still can't order anything unsafe, change the address or skip a warning step, and everything it does is on the Activity page.
- **Splitting an order is caught on the later order, within an hour.** The ₹2,000 warning adds up the user's uncancelled orders from the last hour. Orders placed further apart aren't linked.
- **Allergen checks are only as good as the listed allergens.** Twiggy has data for 7. Anything else gets a "can't verify" warning. We don't model cross-contamination.
- **One server only.** Rate limits and the lock on each chat live in memory.
- **Rate limits trust the proxy's address header**, so a determined visitor could dodge them by forging it.
- **Eval, demo and "try to break it" users are never deleted.** A daily clean-up would be the next step.
- **Search filters in Python**, not SQL. That's fast for 3,000 dishes and wouldn't be for a million.
- **A group's host confirms for everyone.** Guests don't approve the final bill.
