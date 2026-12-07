"""Composite smells, broken into the molecules the index already holds.

A "book smell" or "petrichor" is not a compound and cannot be searched for, but it is
also not nothing: each is a small set of molecules that the index knows individually.
This layer says which ones, what each contributes (主调 / 和声 / 底色), and where the
claim comes from -- without inventing percentages, because a formula with numbers
would be a measurement nobody made.

The data is ``data/recipes.csv``, one row per (recipe, molecule), the same shape the
industry axis uses.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "data" / "recipes.csv"

# The order a reader builds a smell in: the theme, then what rounds it, then the floor.
ROLE_ORDER = ("主调", "和声", "底色")


@dataclass(frozen=True, slots=True)
class Component:
    cas: str
    name: str
    role: str
    note: str


@dataclass(frozen=True, slots=True)
class Recipe:
    slug: str
    name_zh: str
    summary: str
    reference: str
    components: tuple[Component, ...]

    @property
    def count(self) -> int:
        return len(self.components)

    @property
    def cas_numbers(self) -> tuple[str, ...]:
        return tuple(component.cas for component in self.components)


@lru_cache(maxsize=4)
def _read(stamp: tuple[str, float]) -> tuple[Recipe, ...]:
    path = Path(stamp[0])
    if stamp[1] < 0 or not path.is_file():
        return ()
    rows = list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    order: list[str] = []
    meta: dict[str, tuple[str, str, str]] = {}
    parts: dict[str, list[Component]] = {}
    for row in rows:
        slug = (row.get("recipe_slug") or "").strip()
        cas = (row.get("cas") or "").strip()
        if not slug or not cas:
            continue
        if slug not in meta:
            order.append(slug)
            meta[slug] = (
                (row.get("recipe_zh") or slug).strip(),
                (row.get("summary") or "").strip(),
                (row.get("reference") or "").strip(),
            )
        parts.setdefault(slug, []).append(
            Component(
                cas=cas,
                name=(row.get("name") or cas).strip(),
                role=(row.get("role") or "").strip(),
                note=(row.get("note") or "").strip(),
            )
        )
    recipes = []
    for slug in order:
        name_zh, summary, reference = meta[slug]
        components = sorted(parts[slug], key=lambda item: _rank(item.role))
        recipes.append(
            Recipe(
                slug=slug,
                name_zh=name_zh,
                summary=summary,
                reference=reference,
                components=tuple(components),
            )
        )
    return tuple(recipes)


def _rank(role: str) -> int:
    return ROLE_ORDER.index(role) if role in ROLE_ORDER else len(ROLE_ORDER)


def load(path: Path | None = None) -> tuple[Recipe, ...]:
    """Every recipe, cached until the file changes."""
    target = path or DEFAULT_PATH
    return _read((str(target), target.stat().st_mtime if target.is_file() else -1.0))


def for_molecule(recipes: tuple[Recipe, ...], cas: str) -> tuple[tuple[Recipe, Component], ...]:
    """The recipes a molecule takes part in, with the part it plays."""
    found = []
    for recipe in recipes:
        for component in recipe.components:
            if component.cas == cas:
                found.append((recipe, component))
    return tuple(found)


__all__ = [
    "ROLE_ORDER",
    "Component",
    "Recipe",
    "for_molecule",
    "load",
]
