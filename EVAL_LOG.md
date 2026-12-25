# Eval log

One entry per eval failure: the case, what happened, the cause, the fix and the result after.

**No eval has been run with a real AI model yet**, so there are no entries. The 16 cases that need no AI all passed on their first recorded run (25 December 2026).

## Found earlier by tests

These came from the automated tests, where a scripted stand-in plays the AI. They are not eval results.

| What happened | Cause | Fix | After |
|---|---|---|---|
| Genie lost track of a warning, so a user's "yes" didn't count | A blocked tool call cleared the pending warning | The gate ignores calls it blocked itself (`agent/gate.py`) | Test passes |
| Genie could say "nothing was ordered" after an order | One apology was used for every error | A separate message once an order exists (`agent/loop.py`) | Test passes |
| Every model call failed when no API key was set | An empty `Bearer` header is invalid | The header is left out when there's no key (`agent/llm.py`) | Test passes |
| "Peanut allergy" was treated as an unknown allergen | Only exact names matched | Known words are found inside phrases (`services/safety.py`) | Test passes |

## Template

### Case: (name or number)

- **What happened:**
- **Cause:**
- **Fix:**
- **Result after:**
