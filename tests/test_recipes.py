from __future__ import annotations

import csv
import io
import re
from pathlib import Path

from fastapi.testclient import TestClient

from olfactory_map.services import recipes


def test_a_recipe_keeps_its_roles_in_the_order_a_smell_is_built() -> None:
    mix = recipes.load()
    book = next(item for item in mix if item.slug == "old-book")

    assert book.name_zh.startswith("旧书味")
    assert [component.role for component in book.components][:2] == ["主调", "和声"]
    assert book.components[-1].role == "底色"


PUBLISHED_SLUGS = frozenset(
    {
        "old-book",
        "petrichor",
        "popcorn",
        "toast",
        "coffee",
        "cut-grass",
        "sea-air",
        "new-tire",
        "leather",
        "pool",
    }
)


def test_published_recipe_slugs_are_never_renamed() -> None:
    """`/recipes#old-book` is an anchor other people link to, dataset versions included.

    The set grows: a new smell gets a new slug. Renaming or dropping one breaks links
    that are already out there, so this test makes that a deliberate act, not a tidy-up.
    """
    published = {recipe.slug for recipe in recipes.load()}

    assert published >= PUBLISHED_SLUGS
    assert all(re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", slug) for slug in published)


def test_every_component_is_a_molecule_the_index_already_holds() -> None:
    """A recipe pointing at a CAS the index lacks would be a dead link."""
    repo = Path(__file__).resolve().parents[1]
    molecules = csv.DictReader(
        io.StringIO((repo / "data" / "dataset" / "molecules.csv").read_text(encoding="utf-8-sig"))
    )
    known = {row["cas"] for row in molecules}
    used = {cas for recipe in recipes.load() for cas in recipe.cas_numbers}

    assert used <= known


def test_the_old_book_recipe_is_not_just_paper_and_ink() -> None:
    """The claim the layer exists for: four reaction families, not two ingredients."""
    mix = recipes.load()
    book = next(item for item in mix if item.slug == "old-book")
    notes = " ".join(component.note for component in book.components)

    assert "木质素" in notes
    assert "霉菌" in notes or "霉" in notes
    # Ink is mentioned, but as one contributor among several.
    assert "油墨" in book.summary


def test_a_molecule_knows_which_recipes_it_is_part_of() -> None:
    found = recipes.for_molecule(recipes.load(), "121-33-5")

    assert [recipe.slug for recipe, _component in found] == ["old-book"]
    assert found[0][1].role == "主调"


def test_the_page_renders_every_recipe(client: TestClient) -> None:
    page = client.get("/recipes").text

    assert "旧书味" in page
    assert "雨后土味" in page
    assert "这里没有比例" in page


def test_the_api_returns_the_same_components(client: TestClient) -> None:
    items = client.get("/api/v1/recipes").json()

    assert {item["slug"] for item in items} >= {"old-book", "petrichor", "pool"}
    book = next(item for item in items if item["slug"] == "old-book")
    assert {"cas", "name", "role", "note"} <= set(book["components"][0])
