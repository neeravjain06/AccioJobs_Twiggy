"""PRD 7.1 diet and 7.2 allergens, as pure functions."""
from types import SimpleNamespace

import pytest

from app.services.safety import Limits, blocked, parse_allergens


def dish(name="Test Dish", veg_type="veg", jain=False, allergens=()):
    return SimpleNamespace(name=name, veg_type=veg_type, jain_friendly=jain, allergens=list(allergens))


def code(d, diet, allergens=(), unverified=()):
    refusal = blocked(d, Limits(frozenset({diet}), frozenset(allergens), frozenset(unverified)))
    return refusal and refusal[0]


@pytest.mark.parametrize("diet, veg, veg_jain, egg, nonveg", [
    ("veg", True, True, False, False),
    ("eggetarian", True, True, True, False),
    ("jain", False, True, False, False),
    ("nonveg", True, True, True, True),
])
def test_diet_table(diet, veg, veg_jain, egg, nonveg):
    dishes = [dish(), dish(jain=True), dish(veg_type="egg"), dish(veg_type="nonveg")]
    assert [code(d, diet) is None for d in dishes] == [veg, veg_jain, egg, nonveg]


def test_jain_flag_alone_is_not_enough():
    assert code(dish(veg_type="nonveg", jain=True), "jain") == "DIET_BLOCKED"


def test_any_allergen_overlap_is_blocked():
    d = dish(allergens=["dairy", "gluten"])
    assert code(d, "nonveg", ["gluten", "peanut"]) == "ALLERGEN_BLOCKED"
    assert code(d, "nonveg", ["peanut"]) is None


def test_diet_is_reported_before_allergens():
    assert code(dish(veg_type="nonveg", allergens=["egg"]), "veg", ["egg"]) == "DIET_BLOCKED"


def test_unverified_allergen_blocks_dishes_that_name_it():
    assert code(dish("Fish Fry (Large)", "nonveg"), "nonveg", unverified=["fish"]) == "ALLERGEN_BLOCKED"
    assert code(dish("Shellfish Bowl", "nonveg"), "nonveg", unverified=["fish"]) is None


@pytest.mark.parametrize("word, known", [
    ("milk", {"dairy"}), ("Lactose", {"dairy"}), ("wheat", {"gluten"}),
    ("prawns", {"shellfish"}), ("shrimp", {"shellfish"}), ("crab", {"shellfish"}),
    ("groundnuts", {"peanut"}), ("cashew", {"tree_nut"}), ("almonds", {"tree_nut"}),
    ("nuts", {"peanut", "tree_nut"}), ("Tree Nuts", {"tree_nut"}), ("tree-nut", {"tree_nut"}),
    ("peanuts", {"peanut"}), ("eggs", {"egg"}), ("soya", {"soy"}), (" shellfish ", {"shellfish"}),
    ("peanut allergy", {"peanut"}), ("no milk products", {"dairy"}), ("peanut-free", {"peanut"}),
    ("allergic to tree nuts and eggs", {"tree_nut", "egg"}), ("shell fish", {"shellfish"}),
    ("lobster", {"shellfish"}), ("walnuts", {"tree_nut"}), ("pistachio", {"tree_nut"}),
    ("cheese", {"dairy"}), ("paneer", {"dairy"}),
])
def test_common_words_map_to_tags(word, known):
    assert parse_allergens([word]) == (known, set())


def test_unknown_words_are_unverified_and_blanks_ignored():
    assert parse_allergens(["Fish", "", " ", "peanut"]) == ({"peanut"}, {"fish"})
    assert parse_allergens(["seafood"]) == ({"shellfish"}, {"fish"})
    assert parse_allergens(["peanut and sesame allergy"]) == ({"peanut"}, {"sesame"})


def test_sentences_leave_no_stray_words():
    assert parse_allergens(["I'm allergic to peanuts"]) == ({"peanut"}, set())
    assert parse_allergens(["none"]) == parse_allergens(["No allergies"]) == (set(), set())
    assert parse_allergens(["I have a severe fish allergy"]) == (set(), {"fish"})


def test_unverified_words_match_whole_words_only():
    assert code(dish("Butter Chicken", "nonveg"), "nonveg", unverified=["butt"]) is None
    assert code(dish("Mushroom Soup"), "nonveg", unverified=["mushrooms"]) == "ALLERGEN_BLOCKED"


def test_everyday_words_saved_in_a_profile_still_protect():
    profile = SimpleNamespace(diet="veg", allergens=["milk"], unverified_allergens=["peanut allergy"])
    limits = Limits.of(profile)
    assert limits.allergens == {"dairy", "peanut"} and not limits.unverified


@pytest.mark.parametrize("word, tags", [
    ("hazelnut", {"tree_nut"}), ("pecans", {"tree_nut"}), ("badam", {"tree_nut"}), ("kaju", {"tree_nut"}),
    ("moongfali", {"peanut"}), ("mungfali", {"peanut"}), ("peanut butter", {"peanut"}),
    ("celiac", {"gluten"}), ("maida", {"gluten"}), ("doodh", {"dairy"}), ("butter", {"dairy"}),
    ("ghee", {"dairy"}), ("curd", {"dairy"}), ("tofu", {"soy"}), ("anda", {"egg"}), ("jhinga", {"shellfish"}),
])
def test_more_everyday_words(word, tags):
    assert parse_allergens([f"{word} allergy"]) == (tags, set())


@pytest.mark.parametrize("word, diet, allergens", [
    ("vegan", "veg", {"dairy", "egg"}), ("jain", "jain", set()), ("eggetarian", "eggetarian", set()),
    ("vegetarian", "veg", set()), ("non veg", "veg", set()), ("meat", "eggetarian", set()),
])
def test_a_diet_said_in_chat_is_a_limit_not_an_unknown_allergen(word, diet, allergens):
    nobody = SimpleNamespace(diet="nonveg", allergens=[], unverified_allergens=[])
    limits = Limits.of(nobody, [word])
    assert diet in limits.diets and limits.allergens == allergens and not limits.unverified
    # Saved in a profile's "other allergies" box, it must mean the same after being split up.
    known, other = parse_allergens([word])
    saved = SimpleNamespace(diet="nonveg", allergens=sorted(known), unverified_allergens=sorted(other))
    assert Limits.of(saved) == limits
