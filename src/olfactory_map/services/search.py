"""Query helpers for the public API."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Select, false, func, or_, select
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    Descriptor,
    DescriptorConcept,
    Molecule,
    MoleculeCas,
    MoleculeDescriptor,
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


LIKE_ESCAPE = "\\"


def _escape_like(text: str) -> str:
    """Escape LIKE wildcards so a literal ``%`` or ``_`` in a query stays literal."""
    return (
        text.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2)
        .replace("%", f"{LIKE_ESCAPE}%")
        .replace("_", f"{LIKE_ESCAPE}_")
    )


def _text_conditions(text: str) -> list[ColumnElement[bool]]:
    """Every field a free-text query should reach.

    People paste whatever they have: a CAS number, a name, an InChIKey from a
    paper, a molecular formula, a SMILES string, or just the smell they remember.
    Searching only names and CAS would return nothing for most of those.
    """
    escaped = _escape_like(text)
    contains = f"%{escaped}%"
    prefix = f"{escaped}%"
    conditions: list[ColumnElement[bool]] = [
        Molecule.preferred_name.ilike(contains, escape=LIKE_ESCAPE),
        Molecule.iupac_name.ilike(contains, escape=LIKE_ESCAPE),
        # InChIKey is usually pasted in full or as the 14-character skeleton.
        Molecule.inchi_key.ilike(prefix, escape=LIKE_ESCAPE),
        Molecule.formula.ilike(prefix, escape=LIKE_ESCAPE),
        Molecule.smiles.ilike(contains, escape=LIKE_ESCAPE),
    ]

    cas = extract_cas(text)
    if cas:
        conditions.append(Molecule.cas == cas)
        conditions.append(
            Molecule.id.in_(select(MoleculeCas.molecule_id).where(MoleculeCas.cas == cas))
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
        conditions.append(Molecule.id.in_(described))

    return conditions


def _base_query(session: Session, flt: MoleculeFilter) -> Select[Molecule]:
    stmt = select(Molecule)

    if flt.q and (text := flt.q.strip()):
        stmt = stmt.where(or_(*_text_conditions(text)))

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
    stmt = _base_query(session, flt)
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    page_stmt = (
        stmt.options(
            selectinload(Molecule.descriptor_links)
            .selectinload(MoleculeDescriptor.descriptor)
            .selectinload(Descriptor.concept),
            selectinload(Molecule.source_records).selectinload(SourceRecord.source),
        )
        .order_by(Molecule.preferred_name)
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
        )
    )
    return session.scalars(stmt).unique().first()
