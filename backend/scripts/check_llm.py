"""Check the AI settings in backend/.env with one tiny request: python -m scripts.check_llm"""
import asyncio
import sys

from app import config
from app.agent import llm

TOOL = {"type": "function", "function": {
    "name": "find_food", "description": "Search for dishes.",
    "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}}


async def main() -> None:
    if not config.LLM_API_KEY:
        sys.exit("LLM_API_KEY is empty. Paste your key after the = in backend/.env and save the file.")
    try:
        async for piece in llm.stream([{"role": "user", "content": "Find me a dosa. Use the tool."}], [TOOL]):
            pass
    except llm.LLMError as error:
        sys.exit(f"Not working yet. {error}")
    used = [c["function"]["name"] for c in piece["message"].get("tool_calls", [])]
    print(f"{config.LLM_MODEL} answered and {'can use tools' if used else 'DID NOT use the tool'}. Tokens: {piece['usage']}")


asyncio.run(main())
