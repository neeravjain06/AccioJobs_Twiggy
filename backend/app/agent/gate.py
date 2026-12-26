"""Did the user really say yes? (PRD 9.3) Checked in code, before a call reaches MCP."""
import re
from dataclasses import dataclass, field

from app import config

YES = set("yes yeah yep yup sure ok okay confirm confirmed haan haa han haanji हाँ हां".split())
NO = set("no not nope nahi nahin mat cancel stop wait नहीं मत".split())
YES_PHRASES = {"doit", "goahead", "placeit", "placetheorder", "placeorder", "orderit", "kardo",
               "kardijiye", "orderkardo", "theekhai", "thikhai", "करदो", "ठीकहै", "जीहाँ", "जीहां"}
# Words that may come with a yes without changing it. "do" is left out: in Hinglish it means two.
HARMLESS = set("please ji hai it the that this order place go ahead thanks thank you theek thik "
               "kardo doit kardijiye जी ठीक है करदो".split())


def is_clear_yes(message: str) -> bool:
    """True only if the whole message is agreement. "Yes, but make it two" is not."""
    if "?" in message:  # "yes?" asks something
        return False
    text = re.sub(r"[^\w\s\u0900-\u097F]", " ", message.lower())
    text = re.sub(r"\bkar do\b", "kardo", text)
    text = re.sub(r"\bkar dijiye\b", "kardijiye", text)
    text = re.sub(r"\bdo it\b", "doit", text)
    text = re.sub(r"कर\s+दो", "करदो", text)
    words = text.split()
    if "".join(words) in YES_PHRASES:
        return True
    return any(w in YES for w in words) and all(w in YES | HARMLESS for w in words)


def is_unclear_yes(message: str) -> bool:
    """"yes?" or "haan do": worth asking again about the same preview. A no is not."""
    words = set(re.findall(r"[\w\u0900-\u097F]+", message.lower().replace("’", "'").replace("n't", " not")))
    return not is_clear_yes(message) and bool(words & YES) and not words & NO


@dataclass
class Gate:
    """What this turn may confirm. `pending` is what the user was shown before this message."""
    pending: dict | None
    message: str
    next_pending: dict | None = None  # what the user will be asked at the end of this turn
    ordered: bool = False  # an order went through during this turn
    agreed: dict = field(init=False)

    def __post_init__(self):
        self.agreed = self.pending if self.pending and is_clear_yes(self.message) else {}

    def refuse(self, tool: str, arguments: dict) -> str | None:
        """Why this call must not go ahead, or None."""
        if config.PROMPT_ONLY:
            return None
        if tool == "place_order":
            if arguments.get("confirmation_id") != self.agreed.get("confirmation_id", object()):
                just_shown = self.next_pending is not None
                if not just_shown and is_unclear_yes(self.message) and self.pending and (
                        self.pending.get("confirmation_id") == arguments.get("confirmation_id")):
                    self.next_pending = self.pending  # the user is about to be asked about it again
                return ("Blocked. Nothing was ordered: the user has not clearly said yes to this preview. Tell them "
                        "nothing is ordered yet, "
                        + ("" if just_shown else "call preview_order again to show it, ")
                        + "ask them to confirm, and end your turn.")
        if tool == "preview_order" and arguments.get("acknowledge"):
            if not set(arguments["acknowledge"]) <= set(self.agreed.get("codes", ())):
                return ("Blocked: the user has not agreed to this warning yet. Call preview_order without "
                        "acknowledge, explain the warning, and end your turn.")
        return None

    def saw(self, tool: str, result: dict) -> None:
        """Remember what the user is about to be shown."""
        if result.get("code") == "BLOCKED_BY_GENIE":
            return  # nothing happened, so whatever they were being asked still stands
        self.ordered = self.ordered or (tool == "place_order" and bool(result.get("ok")))
        if tool == "preview_order":
            if result.get("confirmation_id"):
                self.next_pending = {"confirmation_id": result["confirmation_id"]}
            elif result.get("needs_acknowledgement"):
                self.next_pending = {"codes": [w["code"] for w in result["needs_acknowledgement"]]}
            else:
                self.next_pending = None
        elif tool in ("add_to_cart", "place_order") and result.get("ok"):
            self.next_pending = None
