"""Load and seed the bilingual descriptor vocabulary.

The JSON file under ``olfactory_map/data`` is the source of truth: it pairs
Chinese and English aliases under language-independent concept slugs so that a
query for 花香 and a query for "floral" hit the same rows.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from importlib import resources

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Descriptor, DescriptorConcept, MoleculeDescriptor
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
    descriptors_removed: int = 0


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


@lru_cache(maxsize=1)
def term_zh_map() -> dict[str, str]:
    """English alias -> its own Chinese word, e.g. ``paint`` -> ``油漆味``.

    The concept a term belongs to has a Chinese *category* (``chemical`` -> 化学),
    which is a grouping, not a translation: printing 化学 where the word is "paint"
    reads as a wrong translation. Terms without an entry simply have no Chinese yet.
    """
    raw = json.loads(
        resources.files("olfactory_map.data").joinpath(VOCAB_RESOURCE).read_text(encoding="utf-8")
    )
    entries = raw.get("term_zh") or {}
    return {
        normalize_term(str(term)): str(zh) for term, zh in entries.items() if normalize_term(term)
    }


def term_zh(term: str | None) -> str | None:
    """The Chinese word for one descriptor term, or ``None`` when we have none."""
    if not term:
        return None
    return term_zh_map().get(normalize_term(term))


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
    """Insert any missing concept/descriptor rows, and drop aliases the file removed.

    Idempotent. Deleting matters as much as inserting: when an alias is taken out of
    the JSON (``hummus`` was not a smell), a row that stays behind keeps showing up on
    the vocabulary page and keeps matching searches. An alias a molecule actually
    links to is never deleted -- that would silently drop data.
    """
    concepts_created = 0
    descriptors_created = 0
    descriptors_removed = 0
    vocabulary = concepts if concepts is not None else load_vocab()
    wanted = {
        (lang, normalize_term(alias))
        for concept in vocabulary
        for lang, aliases in concept.terms.items()
        for alias in aliases
        if normalize_term(alias)
    }

    for concept in vocabulary:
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

    linked = {
        descriptor_id
        for (descriptor_id,) in session.execute(
            select(MoleculeDescriptor.descriptor_id).distinct()
        )
    }
    for descriptor in session.scalars(select(Descriptor)):
        if (descriptor.lang, descriptor.normalized) in wanted:
            continue
        if descriptor.id in linked:
            continue
        session.delete(descriptor)
        descriptors_removed += 1
    session.flush()

    return SeedStats(
        concepts_created=concepts_created,
        descriptors_created=descriptors_created,
        descriptors_removed=descriptors_removed,
    )


@dataclass(frozen=True, slots=True)
class Candidate:
    """One concept that looks like the right home for an unclassified term."""

    concept_slug: str
    matched_term: str
    score: float


@dataclass(frozen=True, slots=True)
class GapSuggestion:
    """An unclassified descriptor term and the concepts it resembles."""

    term: str
    lang: str
    molecules: int
    candidates: tuple[Candidate, ...]


@dataclass(frozen=True, slots=True)
class NearDuplicate:
    """Two terms that claim different concepts but read almost the same."""

    lang: str
    term: str
    concept_slug: str
    other_term: str
    other_concept_slug: str
    score: float


def _similarity(left: str, right: str) -> float:
    """Cheap string similarity; containment counts as a strong hint."""
    if left == right:
        return 1.0
    ratio = SequenceMatcher(None, left, right).ratio()
    shorter, longer = (left, right) if len(left) <= len(right) else (right, left)
    if len(shorter) >= 4 and shorter in longer:
        ratio = max(ratio, 0.85)
    return ratio


def suggest_gap_concepts(
    session: Session, *, threshold: float = 0.7, per_term: int = 3
) -> list[GapSuggestion]:
    """Propose a concept for every descriptor that has none.

    Advisory only: a wrong merge silently makes a search return the wrong
    molecules, so this proposes and a human confirms by editing the vocabulary.
    """
    known = session.execute(
        select(Descriptor.lang, Descriptor.normalized, DescriptorConcept.slug)
        .join(DescriptorConcept, DescriptorConcept.id == Descriptor.concept_id)
        .order_by(Descriptor.lang, Descriptor.normalized)
    ).all()

    gaps = session.execute(
        select(
            Descriptor.lang,
            Descriptor.normalized,
            func.count(MoleculeDescriptor.molecule_id),
        )
        .join(MoleculeDescriptor, MoleculeDescriptor.descriptor_id == Descriptor.id, isouter=True)
        .where(Descriptor.concept_id.is_(None))
        .group_by(Descriptor.lang, Descriptor.normalized)
        .order_by(func.count(MoleculeDescriptor.molecule_id).desc())
    ).all()

    suggestions: list[GapSuggestion] = []
    for lang, normalized, molecules in gaps:
        best: dict[str, Candidate] = {}
        for other_lang, other_term, slug in known:
            if other_lang != lang:
                continue
            score = _similarity(normalized, other_term)
            if score < threshold:
                continue
            current = best.get(slug)
            if current is None or score > current.score:
                best[slug] = Candidate(concept_slug=slug, matched_term=other_term, score=score)
        ranked = tuple(sorted(best.values(), key=lambda item: -item.score)[:per_term])
        if ranked:
            suggestions.append(
                GapSuggestion(
                    term=normalized, lang=lang, molecules=int(molecules or 0), candidates=ranked
                )
            )
    return suggestions


def find_near_duplicate_terms(session: Session, *, threshold: float = 0.9) -> list[NearDuplicate]:
    """Find terms that sit in different concepts but read almost the same.

    Two concepts for one idea split every search in half, so these pairs are
    worth a look before the vocabulary grows further.
    """
    known = session.execute(
        select(Descriptor.lang, Descriptor.normalized, DescriptorConcept.slug)
        .join(DescriptorConcept, DescriptorConcept.id == Descriptor.concept_id)
        .order_by(Descriptor.lang, Descriptor.normalized, DescriptorConcept.slug)
    ).all()

    found: list[NearDuplicate] = []
    for index, (lang, term, slug) in enumerate(known):
        for other_lang, other_term, other_slug in known[index + 1 :]:
            if other_lang != lang or other_slug == slug:
                continue
            score = _similarity(term, other_term)
            if score >= threshold:
                found.append(
                    NearDuplicate(
                        lang=lang,
                        term=term,
                        concept_slug=slug,
                        other_term=other_term,
                        other_concept_slug=other_slug,
                        score=score,
                    )
                )
    return sorted(found, key=lambda item: -item.score)
