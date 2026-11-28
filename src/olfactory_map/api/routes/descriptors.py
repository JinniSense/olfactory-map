"""Descriptor vocabulary endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Query
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ...models import Descriptor, DescriptorConcept
from ...services.descriptors import normalize_term
from ..deps import SessionDep
from ..schemas import ConceptOut, DescriptorOut

router = APIRouter(prefix="/descriptors", tags=["descriptors"])


def _to_out(descriptor: Descriptor) -> DescriptorOut:
    concept = descriptor.concept
    return DescriptorOut(
        id=descriptor.id,
        lang=descriptor.lang,
        text=descriptor.text,
        normalized=descriptor.normalized,
        concept_slug=concept.slug if concept else None,
        category=concept.category if concept else None,
    )


@router.get("", response_model=list[DescriptorOut], summary="List vocabulary terms")
def list_descriptors(
    session: SessionDep,
    lang: str | None = Query(default=None, description="zh or en"),
    q: str | None = Query(default=None, description="Substring match on the term"),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[DescriptorOut]:
    stmt = select(Descriptor).options(selectinload(Descriptor.concept))
    if lang:
        stmt = stmt.where(Descriptor.lang == lang)
    if q:
        stmt = stmt.where(Descriptor.normalized.contains(normalize_term(q)))
    stmt = stmt.order_by(Descriptor.lang, Descriptor.normalized).limit(limit)
    return [_to_out(descriptor) for descriptor in session.scalars(stmt)]


@router.get("/concepts", response_model=list[ConceptOut], summary="Bilingual concept groups")
def list_concepts(session: SessionDep) -> list[ConceptOut]:
    concepts = session.scalars(
        select(DescriptorConcept)
        .options(selectinload(DescriptorConcept.descriptors))
        .order_by(DescriptorConcept.slug)
    )
    return [
        ConceptOut(
            slug=concept.slug,
            category=concept.category,
            descriptors=[
                _to_out(descriptor)
                for descriptor in sorted(concept.descriptors, key=lambda d: (d.lang, d.normalized))
            ],
        )
        for concept in concepts
    ]
