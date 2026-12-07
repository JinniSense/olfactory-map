"""Query helpers for the public API."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, case, false, func, or_, select
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    Descriptor,
    DescriptorConcept,
    Molecule,
    MoleculeCas,
    MoleculeDescriptor,
    MoleculeName,
    Source,
    SourceRecord,
)
from .cas import extract_cas
from .descriptors import normalize_term
from .merge import resolve_cas


@dataclass(frozen=True, slots=True)
class MoleculeFilter:
    """All supported ``GET /molecules`` filters."""

    q: str | None = None
    descriptor: str | None = None
    concept: str | None = None
    category: str | None = None
    lang: str | None = None
    source: str | None = None
    limit: int = 20
    offset: int = 0


def resolve_concept_ids(session: Session, term: str) -> list[int]:
    """Resolve a concept slug (``floral``) or any of its terms (``花香``) to concept ids."""
    key = normalize_term(term)
    if not key:
        return []
    by_slug = session.scalars(
        select(DescriptorConcept.id).where(DescriptorConcept.slug == key)
    ).all()
    if by_slug:
        return [int(concept_id) for concept_id in by_slug]
    by_term = session.scalars(
        select(Descriptor.concept_id).where(
            Descriptor.normalized == key, Descriptor.concept_id.is_not(None)
        )
    ).all()
    return sorted({int(concept_id) for concept_id in by_term if concept_id is not None})


def concept_for_term(session: Session, term: str) -> DescriptorConcept | None:
    """The one concept a free-text word names, if it names exactly one.

    Used to tell the reader why a Chinese smell word returned results: the word is in
    the vocabulary, so the search answered with the whole concept.
    """
    concept_ids = resolve_concept_ids(session, term)
    if len(concept_ids) != 1:
        return None
    return session.get(DescriptorConcept, concept_ids[0])


def _concept_members(concept_ids: Sequence[int]) -> ColumnElement[bool]:
    """Molecules carrying any descriptor that belongs to these concepts."""
    return Molecule.id.in_(
        select(MoleculeDescriptor.molecule_id).where(
            MoleculeDescriptor.descriptor_id.in_(
                select(Descriptor.id).where(Descriptor.concept_id.in_(concept_ids))
            )
        )
    )


def resolve_category(session: Session, term: str) -> str | None:
    """Resolve a category to its label.

    Accepts the label itself (``花香``) or any concept inside it (``floral``), so
    "everything in this family" is reachable from either end of the vocabulary.
    """
    value = (term or "").strip()
    if not value:
        return None
    exact = session.scalar(
        select(DescriptorConcept.category).where(DescriptorConcept.category == value).limit(1)
    )
    if exact:
        return exact
    by_concept = session.scalar(
        select(DescriptorConcept.category)
        .where(
            DescriptorConcept.slug == normalize_term(value),
            DescriptorConcept.category.is_not(None),
        )
        .limit(1)
    )
    return by_concept


LIKE_ESCAPE = "\\"


def _escape_like(text: str) -> str:
    """Escape LIKE wildcards so a literal ``%`` or ``_`` in a query stays literal."""
    return (
        text.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2)
        .replace("%", f"{LIKE_ESCAPE}%")
        .replace("_", f"{LIKE_ESCAPE}_")
    )


def _text_matches(
    text: str, *, concept_ids: Sequence[int] = ()
) -> list[tuple[int, ColumnElement[bool]]]:
    """Every field a free-text query should reach, with a relevance score each.

    People paste whatever they have: a CAS number, a name, an InChIKey from a
    paper, a molecular formula, a SMILES string, or just the smell they remember.
    Searching only names and CAS would return nothing for most of those.

    ``concept_ids`` is the vocabulary answering back: when the query *is* a word the
    vocabulary knows (``果香``, ``roasted``), the whole concept matches, not just the
    rows whose English text happens to contain the word. That is the difference between
    a Chinese site and a Chinese skin: 果香 finds the 102 fruity molecules.

    The same list feeds both the WHERE clause and the ranking, so a field can
    never be searchable but unranked. Scores are ordered best first because a
    ``CASE`` stops at the first matching branch.
    """
    lowered = text.lower()
    escaped = _escape_like(lowered)
    contains = f"%{escaped}%"
    prefix = f"{escaped}%"
    name = func.lower(Molecule.preferred_name)

    matches: list[tuple[int, ColumnElement[bool]]] = [
        (90, Molecule.inchi_key.ilike(prefix, escape=LIKE_ESCAPE)),
        (80, name == lowered),
        (
            78,
            Molecule.id.in_(
                select(MoleculeName.molecule_id).where(func.lower(MoleculeName.text) == lowered)
            ),
        ),
        (70, name.like(prefix, escape=LIKE_ESCAPE)),
        (60, Molecule.formula.ilike(prefix, escape=LIKE_ESCAPE)),
        (
            55,
            Molecule.id.in_(
                select(MoleculeName.molecule_id).where(
                    MoleculeName.text.ilike(contains, escape=LIKE_ESCAPE)
                )
            ),
        ),
        (50, name.like(contains, escape=LIKE_ESCAPE)),
        (40, Molecule.iupac_name.ilike(contains, escape=LIKE_ESCAPE)),
        (30, Molecule.smiles.ilike(contains, escape=LIKE_ESCAPE)),
    ]

    # A CAS number, current or merged away, pins down exactly one molecule, so it
    # outranks every name match.
    cas = extract_cas(text)
    if cas:
        matches.append((100, Molecule.cas == cas))
        matches.append(
            (100, Molecule.id.in_(select(MoleculeCas.molecule_id).where(MoleculeCas.cas == cas)))
        )

    # Descriptor text, so "rose" finds molecules described as rose even when the
    # name says nothing about it.
    normalized = normalize_term(text)
    if normalized:
        described = (
            select(MoleculeDescriptor.molecule_id)
            .join(Descriptor, Descriptor.id == MoleculeDescriptor.descriptor_id)
            .where(Descriptor.normalized.ilike(f"%{_escape_like(normalized)}%", escape=LIKE_ESCAPE))
        )
        matches.append((20, Molecule.id.in_(described)))

    # The vocabulary behind that word: 果香 is not written on any English descriptor
    # row, but it names the concept those rows belong to.
    if concept_ids:
        matches.append((25, _concept_members(concept_ids)))

    return matches


def _relevance(matches: list[tuple[int, ColumnElement[bool]]]) -> ColumnElement[int]:
    """Score a row by its best match; a ``CASE`` keeps the first true branch."""
    return case(*[(condition, score) for score, condition in matches], else_=0)


def _source_count() -> ColumnElement[int]:
    """How many sources cover a molecule: a cross-source hit is the better answer."""
    return (
        select(func.count(func.distinct(SourceRecord.source_id)))
        .where(SourceRecord.molecule_id == Molecule.id)
        .correlate(Molecule)
        .scalar_subquery()
    )


def _ordering(text: str | None, concept_ids: Sequence[int] = ()) -> list[ColumnElement[Any]]:
    """Relevance first for a search, plain alphabetical for browsing.

    Without a query there is nothing to rank against, so filters such as
    ``concept=floral`` keep their stable name ordering.
    """
    if text is None:
        return [Molecule.preferred_name.asc(), Molecule.cas.asc()]
    return [
        _relevance(_text_matches(text, concept_ids=concept_ids)).desc(),
        _source_count().desc(),
        Molecule.preferred_name.asc(),
        Molecule.cas.asc(),
    ]


def _base_query(
    session: Session, flt: MoleculeFilter, *, concept_ids: Sequence[int] = ()
) -> Select[Molecule]:
    stmt = select(Molecule)

    if flt.q and (text := flt.q.strip()):
        stmt = stmt.where(
            or_(*[condition for _, condition in _text_matches(text, concept_ids=concept_ids)])
        )

    if flt.descriptor:
        normalized = normalize_term(flt.descriptor)
        descriptor_ids = select(MoleculeDescriptor.molecule_id).join(
            Descriptor, Descriptor.id == MoleculeDescriptor.descriptor_id
        )
        descriptor_ids = descriptor_ids.where(Descriptor.normalized == normalized)
        if flt.lang:
            descriptor_ids = descriptor_ids.where(Descriptor.lang == flt.lang)
        stmt = stmt.where(Molecule.id.in_(descriptor_ids))

    if flt.concept:
        concept_ids = resolve_concept_ids(session, flt.concept)
        if not concept_ids:
            return stmt.where(false())
        members = select(MoleculeDescriptor.molecule_id).where(
            MoleculeDescriptor.descriptor_id.in_(
                select(Descriptor.id).where(Descriptor.concept_id.in_(concept_ids))
            )
        )
        if flt.lang:
            members = members.join(Descriptor, Descriptor.id == MoleculeDescriptor.descriptor_id)
            members = members.where(Descriptor.lang == flt.lang)
        stmt = stmt.where(Molecule.id.in_(members))

    if flt.category:
        # "Everything in this family": a scent is rarely one concept, and a search
        # for 花香 should reach 紫罗兰 too.
        category = resolve_category(session, flt.category)
        if category is None:
            return stmt.where(false())
        family = (
            select(MoleculeDescriptor.molecule_id)
            .join(Descriptor, Descriptor.id == MoleculeDescriptor.descriptor_id)
            .join(DescriptorConcept, DescriptorConcept.id == Descriptor.concept_id)
            .where(DescriptorConcept.category == category)
        )
        if flt.lang:
            family = family.where(Descriptor.lang == flt.lang)
        stmt = stmt.where(Molecule.id.in_(family))

    if flt.source:
        # A molecule may have several records in one source, so EXISTS keeps it unique.
        stmt = stmt.where(
            select(SourceRecord.id)
            .join(Source, Source.id == SourceRecord.source_id)
            .where(SourceRecord.molecule_id == Molecule.id, Source.slug == flt.source)
            .exists()
        )

    return stmt


def search_molecules(session: Session, flt: MoleculeFilter) -> tuple[list[Molecule], int]:
    """Return one page of matching molecules plus the unpaged total."""
    text = flt.q.strip() if flt.q else ""
    concept_ids = resolve_concept_ids(session, text) if text else []
    stmt = _base_query(session, flt, concept_ids=concept_ids)
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    page_stmt = (
        stmt.options(
            selectinload(Molecule.descriptor_links)
            .selectinload(MoleculeDescriptor.descriptor)
            .selectinload(Descriptor.concept),
            selectinload(Molecule.source_records).selectinload(SourceRecord.source),
            selectinload(Molecule.names),
        )
        .order_by(*_ordering(text or None, concept_ids))
        .offset(flt.offset)
        .limit(flt.limit)
    )
    return list(session.scalars(page_stmt).unique()), int(total)


def find_molecule_by_cas(session: Session, cas: str) -> Molecule | None:
    """Load a molecule with every relation the detail endpoint exposes.

    A CAS number that was merged away resolves to the surviving molecule.
    """
    molecule = resolve_cas(session, cas)
    if molecule is None:
        return None
    stmt = (
        select(Molecule)
        .where(Molecule.id == molecule.id)
        .options(
            selectinload(Molecule.descriptor_links)
            .selectinload(MoleculeDescriptor.descriptor)
            .selectinload(Descriptor.concept),
            selectinload(Molecule.source_records).selectinload(SourceRecord.source),
            selectinload(Molecule.receptor_activities),
            selectinload(Molecule.sensor_curves),
            selectinload(Molecule.cas_aliases),
            selectinload(Molecule.names),
        )
    )
    return session.scalars(stmt).unique().first()
