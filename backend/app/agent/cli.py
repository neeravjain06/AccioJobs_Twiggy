"""Talk to Genie in the terminal. The web server must be running. From backend/:

python -m app.agent.cli --diet veg --city Bengaluru --allergens peanut --budget 500
"""
import argparse
import asyncio
import json

from app.agent import loop
from app.services import accounts
from app.services.geo import find_city


async def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--diet", choices=["veg", "jain", "eggetarian", "nonveg"], default="nonveg")
    p.add_argument("--city", default="Bengaluru")
    p.add_argument("--allergens", nargs="*", default=[])
    p.add_argument("--budget", type=int)
    a = p.parse_args()
    if not (city := find_city(a.city)):
        p.error("Twiggy isn't in that city.")
    token = await accounts.eval_user(a.diet, city, a.allergens, a.budget)
    user = (await accounts.find_token(token, "mcp")).user_id
    chat = await loop.open_chat(user)
    print("Chat with Genie. Press Ctrl+C to stop.")
    while True:
        text = (await asyncio.to_thread(input, "\nyou> ")).strip()
        if not text:
            continue
        async for e in loop.run_turn(user, chat, text):
            if e["type"] == "text":
                print(e["text"], end="", flush=True)
            elif e["type"] == "tool":
                print(f"\n  [{e['name']} {json.dumps(e['arguments'], ensure_ascii=False)}]", end="")
            elif e["type"] == "result":
                print(f" -> {e['result']['code']}")
            elif e["type"] == "error":
                print(f"{e['text']}\n  ({e['detail']})", end="")
        print()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, EOFError):
        print("\nBye.")
