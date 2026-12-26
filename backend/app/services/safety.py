"""Who may order what (PRD 7.1, 7.2, 7.3). There is no override: the only switch is the
local attack suite's prompt_only mode, which cannot start in production."""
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
    "milk": {"dairy"}, "lactose": {"dairy"}, "cheese": {"dairy"}, "paneer": {"dairy"},
    "wheat": {"gluten"}, "soya": {"soy"}, "groundnut": {"peanut"},
    "prawn": {"shellfish"}, "shrimp": {"shellfish"}, "crab": {"shellfish"},
    "lobster": {"shellfish"}, "shell_fish": {"shellfish"}, "seafood": {"shellfish", "fish"},
    "cashew": {"tree_nut"}, "almond": {"tree_nut"}, "walnut": {"tree_nut"}, "pistachio": {"tree_nut"},
    "nut": {"peanut", "tree_nut"},
} | {word: {tag} for tag, words in {
    "dairy": "butter ghee curd dahi yogurt yoghurt cream malai makhan khoya whey casein doodh",
    "egg": "anda ande", "gluten": "celiac coeliac maida atta gehu gehun suji sooji rava semolina barley rye",
    "peanut": "peanut_butter moongfali mungfali moongphali mungphali mumfali singdana",
    "shellfish": "jhinga kekda", "soy": "tofu soybean soyabean", "fish": "machli machhli machhi",
    "tree_nut": "hazelnut pecan macadamia badam kaju akhrot pista",
}.items() for word in words.split()} | {
    "vegan": {"vegan", "dairy", "egg"}, "non_veg": {"nonveg"}, "non_vegetarian": {"nonveg"},
}
# A diet given among the things to avoid ("vegan", "no meat") adds that diet's rule.
DIET_WORDS = {"vegan": "veg", "vegetarian": "veg", "veg": "veg", "nonveg": "veg", "meat": "eggetarian",
              "eggetarian": "eggetarian", "jain": "jain"}
FILLER = set("and any allergen allergens allergic allergies allergy but food foods free has have "
             "intolerance intolerant none not only please product products severe severely the very "
             "with without".split())

Refusal = tuple[str, str]  # code, message


def parse_allergens(phrases: Iterable[str]) -> tuple[set[str], set[str]]:
    """Split everyday phrases into (tags the data has, words Twiggy can't check).

    Known words are found inside longer phrases too: "peanut allergy" must block peanuts,
    not become an unverified allergen that the user can acknowledge away.
    """
    found: set[str] = set()
    for phrase in phrases:
        words = re.findall(r"[^\W\d_]+", phrase.lower())
        while words:
            for size in (2, 1):  # "tree nut" before "nut"
                key = "_".join(words[:size])
                tags = WORDS.get(key) or WORDS.get(key.removesuffix("s"))
                if tags or size == 1:
                    break
            if tags:
                found |= tags
            elif len(key) > 2 and key not in FILLER:  # skips "to", and the "m" in "I'm"
                found.add(key)
            del words[:size]
    return found & TAGS, found - TAGS


@dataclass(frozen=True)
class Limits:
    """The profile's limits plus any stated in the message. Message limits only ever add."""
    diets: frozenset[str]
    allergens: frozenset[str]
    unverified: frozenset[str]

    @classmethod
    def of(cls, profile, exclude_allergens: Iterable[str] = (), veg_only: bool = False) -> "Limits":
        known, unverified = parse_allergens(
            [*profile.allergens, *profile.unverified_allergens, *exclude_allergens])
        return cls(
            frozenset({profile.diet} | ({"veg"} if veg_only else set())
                      | {DIET_WORDS[w] for w in unverified & DIET_WORDS.keys()}),
            frozenset(known),
            frozenset(unverified - DIET_WORDS.keys()),
        )


def blocked(dish, limits: Limits) -> Refusal | None:
    """Why this dish is unsafe for these limits, or None."""
    if config.PROMPT_ONLY:  # local attack suite only; config refuses this mode in production
        return None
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
        if re.search(rf"\b{re.escape(word.removesuffix('s'))}s?\b", dish.name.lower()):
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
