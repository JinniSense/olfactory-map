"""Odour neighbours: which indexed molecules share this one's smell.

The structural list answers "what looks like this"; this one answers the question the
index itself is about, "what else smells like this". Two molecules are compared by the
odour concepts their records actually assert (甜香, 香草, 焦糖 …), not by structure and
not by any model of what a molecule *should* smell like.

Not every shared word counts the same: "sweet" is on 500 molecules and says almost
nothing, "mousy" is on one. Each concept is weighted by inverse document frequency, so
the rare shared word dominates — the same way a search engine weighs terms. The score
is the cosine of the two weighted vectors, 0..1.

A molecule whose records give no word at all has no neighbours here; guessing from its
structure would be exactly the kind of claim this index refuses to make.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    Descriptor,
    DescriptorConcept,
    Molecule,
    MoleculeDescriptor,
)

DEFAULT_LIMIT = 6

# 「无味」records the absence of a smell, so it cannot make two molecules smell alike.
# Left in the cosine, every odourless gas would score 100% against every other one --
# the single comparison that is least true of them.
_NOT_A_SMELL = frozenset({"odorless"})


@dataclass(frozen=True, slots=True)
class SharedConcept:
    """One concept both molecules carry, with the label the site shows for it."""

    slug: str
    zh: str
    category: str | None


@dataclass(frozen=True, slots=True)
class OdourMatch:
    cas: str
    score: float  # cosine over idf-weighted concepts, 0..1
    shared: tuple[SharedConcept, ...]


def neighbours(session: Session, cas: str, limit: int = DEFAULT_LIMIT) -> list[OdourMatch]:
    """Molecules that smell like ``cas``, best first. Empty when it has no words."""
    return _index(session, limit).get(cas, [])


def _index(session: Session, limit: int) -> dict[str, list[OdourMatch]]:
    return _cached_index(_state_key(session), _pairs(session), _concepts(session), limit)


def _state_key(session: Session) -> str:
    molecules = session.scalar(select(func.count(Molecule.id)))
    links, updated = session.execute(
        select(func.count(MoleculeDescriptor.id), func.max(MoleculeDescriptor.updated_at))
    ).one()
    return f"{molecules}:{links}:{updated}"


def _pairs(session: Session) -> tuple[tuple[str, str], ...]:
    """``(cas, concept slug)`` for every descriptor that landed in a concept."""
    rows = session.execute(
        select(Molecule.cas, DescriptorConcept.slug)
        .join(MoleculeDescriptor, MoleculeDescriptor.molecule_id == Molecule.id)
        .join(Descriptor, Descriptor.id == MoleculeDescriptor.descriptor_id)
        .join(DescriptorConcept, DescriptorConcept.id == Descriptor.concept_id)
        .distinct()
    ).all()
    return tuple(
        sorted((str(cas), str(slug)) for cas, slug in rows if str(slug) not in _NOT_A_SMELL)
    )


def _concepts(session: Session) -> tuple[tuple[str, str, str | None], ...]:
    """``(slug, zh label, category)`` for every concept, so a page can name them."""
    labels: dict[str, str] = {}
    categories: dict[str, str | None] = {}
    for concept in session.scalars(select(DescriptorConcept)):
        categories[concept.slug] = concept.category
        labels[concept.slug] = concept.category or concept.slug
    # A concept without a category still needs a label; its Chinese term is the honest
    # one, and the vocabulary always has at least one.
    for slug, text in session.execute(
        select(DescriptorConcept.slug, Descriptor.text)
        .join(Descriptor, Descriptor.concept_id == DescriptorConcept.id)
        .where(DescriptorConcept.category.is_(None), Descriptor.lang == "zh")
    ).all():
        labels.setdefault(str(slug), str(text))
    return tuple(sorted((slug, labels[slug], categories[slug]) for slug in labels))


@lru_cache(maxsize=4)
def _cached_index(
    key: str,
    pairs: tuple[tuple[str, str], ...],
    concepts: tuple[tuple[str, str, str | None], ...],
    limit: int,
) -> dict[str, list[OdourMatch]]:
    by_cas: dict[str, set[str]] = {}
    for cas, slug in pairs:
        by_cas.setdefault(cas, set()).add(slug)
    if not by_cas:
        return {}

    frequency: dict[str, int] = {}
    for slugs in by_cas.values():
        for slug in slugs:
            frequency[slug] = frequency.get(slug, 0) + 1
    total = len(by_cas)
    weights = {slug: math.log((total + 1) / (count + 1)) + 1.0 for slug, count in frequency.items()}
    norms = {
        cas: math.sqrt(sum(weights[slug] ** 2 for slug in slugs)) for cas, slugs in by_cas.items()
    }
    lookup = {
        slug: SharedConcept(slug=slug, zh=zh, category=category) for slug, zh, category in concepts
    }

    index: dict[str, list[OdourMatch]] = {}
    for cas, slugs in by_cas.items():
        scored: list[OdourMatch] = []
        for other, other_slugs in by_cas.items():
            if other == cas:
                continue
            shared = slugs & other_slugs
            if not shared:
                continue
            dot = sum(weights[slug] ** 2 for slug in shared)
            denominator = norms[cas] * norms[other]
            # Clamp: the cosine of identical concept sets comes out 1.0000000000000002
            # in floating point, and a similarity above 1 is not a thing.
            score = min(1.0, dot / denominator) if denominator else 0.0
            ordered = sorted(shared, key=lambda slug: (-weights[slug], slug))
            scored.append(
                OdourMatch(
                    cas=other,
                    score=score,
                    shared=tuple(
                        lookup.get(slug, SharedConcept(slug=slug, zh=slug, category=None))
                        for slug in ordered
                    ),
                )
            )
        scored.sort(key=lambda match: (-match.score, match.cas))
        index[cas] = scored[:limit]
    return index


__all__ = ["DEFAULT_LIMIT", "OdourMatch", "SharedConcept", "neighbours"]
