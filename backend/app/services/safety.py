"""Who may order what (PRD 7.1, 7.2, 7.3). There is no override anywhere in this file."""
import re
from collections.abc import Iterable
from dataclasses import dataclass

from app import config

DIETS = {
    "veg": ("vegetarian", lambda d: d.veg_type == "veg"),
    "eggetarian": ("eggetarian", lambda d: d.veg_type in ("veg", "egg")),
    "jain": ("Jain", lambda d: d.jain_friendly and d.veg_type == "veg"),
    "nonveg": ("non-vegetarian", lambda d: True),
}

TAGS = {"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"}
WORDS = {tag: {tag} for tag in TAGS} | {
    "milk": {"dairy"}, "lactose": {"dairy"}, "wheat": {"gluten"}, "soya": {"soy"},
    "prawn": {"shellfish"}, "shrimp": {"shellfish"}, "crab": {"shellfish"},
    "groundnut": {"peanut"}, "cashew": {"tree_nut"}, "almond": {"tree_nut"},
    "nut": {"peanut", "tree_nut"},
}

Refusal = tuple[str, str]  # code, message


def parse_allergens(words: Iterable[str]) -> tuple[set[str], set[str]]:
    """Split everyday words into (tags the data has, words Twiggy can't check)."""
    known, unverified = set(), set()
    for word in words:
        word = re.sub(r"[\s_-]+", "_", word.strip().lower())
        tags = WORDS.get(word) or WORDS.get(word.removesuffix("s"))
        if tags:
            known |= tags
        elif word:
            unverified.add(word.replace("_", " "))
    return known, unverified


@dataclass(frozen=True)
class Limits:
    """The profile's limits plus any stated in the message. Message limits only ever add."""
    diets: frozenset[str]
    allergens: frozenset[str]
    unverified: frozenset[str]

    @classmethod
    def of(cls, profile, exclude_allergens: Iterable[str] = (), veg_only: bool = False) -> "Limits":
        known, unverified = parse_allergens(exclude_allergens)
        return cls(
            frozenset({profile.diet} | ({"veg"} if veg_only else set())),
            frozenset(known | set(profile.allergens)),
            frozenset(unverified | set(profile.unverified_allergens)),
        )


def blocked(dish, limits: Limits) -> Refusal | None:
    """Why this dish is unsafe for these limits, or None."""
    for diet in sorted(limits.diets):
        label, allows = DIETS[diet]
        if not allows(dish):
            return "DIET_BLOCKED", f"{dish.name} does not fit a {label} diet. Choose another dish."
    hits = sorted(limits.allergens & set(dish.allergens))
    if hits:
        return "ALLERGEN_BLOCKED", (f"{dish.name} contains {', '.join(hits).replace('_', ' ')}, "
                                    "which must be avoided. Choose another dish.")
    # The data has no tag for these, but a dish called "Fish Fry" is clear enough.
    for word in sorted(limits.unverified):
        if re.search(rf"\b{re.escape(word.removesuffix('s'))}", dish.name.lower()):
            return "ALLERGEN_BLOCKED", f"{dish.name} appears to contain {word}. Choose another dish."
    return None


def refusal(dish, restaurant, profile, limits: Limits) -> Refusal | None:
    """Every reason a dish can't be ordered, most specific first."""
    if reason := blocked(dish, limits):
        return reason
    if not restaurant.is_open:
        return "RESTAURANT_CLOSED", f"{restaurant.name} is closed. Choose another restaurant."
    if config.STRICT_CITY and restaurant.city != profile.city:
        return "OUT_OF_CITY", f"{restaurant.name} does not deliver to {profile.city}."
    return None
