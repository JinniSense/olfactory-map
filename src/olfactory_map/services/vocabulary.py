"""Load and seed the bilingual descriptor vocabulary.

The JSON file under ``olfactory_map/data`` is the source of truth: it pairs
Chinese and English aliases under language-independent concept slugs so that a
query for 花香 and a query for "floral" hit the same rows.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib import resources

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Descriptor, DescriptorConcept
from .descriptors import normalize_term

VOCAB_RESOURCE = "vocab_zh_en.json"


@dataclass(frozen=True, slots=True)
class VocabConcept:
    slug: str
    category: str | None
    terms: Mapping[str, tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class SeedStats:
    concepts_created: int
    descriptors_created: int


def load_vocab() -> tuple[VocabConcept, ...]:
    """Read the packaged bilingual vocabulary."""
    raw = json.loads(
        resources.files("olfactory_map.data").joinpath(VOCAB_RESOURCE).read_text(encoding="utf-8")
    )
    concepts: list[VocabConcept] = []
    for item in raw.get("concepts", []):
        concepts.append(
            VocabConcept(
                slug=str(item["slug"]),
                category=item.get("category"),
                terms={
                    "zh": tuple(item.get("zh", ())),
                    "en": tuple(item.get("en", ())),
                },
            )
        )
    return tuple(concepts)


def build_term_index(
    concepts: Sequence[VocabConcept] | None = None,
) -> dict[tuple[str, str], str]:
    """Map ``(lang, normalized_term) -> concept_slug`` for ingest-time resolution.

    Raises ``ValueError`` if two concepts claim the same alias: an ambiguous
    vocabulary would make ingest silently pick whichever concept loaded last.
    """
    index: dict[tuple[str, str], str] = {}
    for concept in concepts if concepts is not None else load_vocab():
        for lang, aliases in concept.terms.items():
            for alias in aliases:
                normalized = normalize_term(alias)
                if not normalized:
                    continue
                owner = index.get((lang, normalized))
                if owner is not None and owner != concept.slug:
                    raise ValueError(
                        f"descriptor alias {alias!r} ({lang}) is claimed by both "
                        f"{owner!r} and {concept.slug!r}"
                    )
                index[(lang, normalized)] = concept.slug
    return index


def seed_vocabulary(session: Session, concepts: Sequence[VocabConcept] | None = None) -> SeedStats:
    """Insert any missing concept/descriptor rows. Idempotent."""
    concepts_created = 0
    descriptors_created = 0

    for concept in concepts if concepts is not None else load_vocab():
        concept_row = session.scalar(
            select(DescriptorConcept).where(DescriptorConcept.slug == concept.slug)
        )
        if concept_row is None:
            concept_row = DescriptorConcept(slug=concept.slug, category=concept.category)
            session.add(concept_row)
            session.flush()
            concepts_created += 1
        elif concept_row.category != concept.category:
            concept_row.category = concept.category

        for lang, aliases in concept.terms.items():
            for alias in aliases:
                normalized = normalize_term(alias)
                if not normalized:
                    continue
                existing = session.scalar(
                    select(Descriptor).where(
                        Descriptor.lang == lang, Descriptor.normalized == normalized
                    )
                )
                if existing is None:
                    session.add(
                        Descriptor(
                            lang=lang,
                            text=alias.strip(),
                            normalized=normalized,
                            concept_id=concept_row.id,
                        )
                    )
                    descriptors_created += 1
                elif existing.concept_id is None:
                    existing.concept_id = concept_row.id

    session.flush()
    return SeedStats(concepts_created=concepts_created, descriptors_created=descriptors_created)
