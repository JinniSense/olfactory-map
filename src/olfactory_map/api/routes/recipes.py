"""Composite smells as lists of molecules, for a device rather than a reader."""

from __future__ import annotations

from fastapi import APIRouter

from ...services import recipes
from ..schemas import RecipeComponentOut, RecipeOut

router = APIRouter(prefix="/recipes", tags=["recipes"])


@router.get("", response_model=list[RecipeOut], summary="Composite smells, broken into molecules")
def list_recipes() -> list[RecipeOut]:
    return [
        RecipeOut(
            slug=recipe.slug,
            name_zh=recipe.name_zh,
            summary=recipe.summary,
            reference=recipe.reference,
            components=[
                RecipeComponentOut(
                    cas=component.cas,
                    name=component.name,
                    role=component.role,
                    note=component.note,
                )
                for component in recipe.components
            ],
        )
        for recipe in recipes.load()
    ]
