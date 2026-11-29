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


def _base_query(session: Session, flt: MoleculeFilter) -> Select[Molecule]:
    stmt = select(Molecule)

    if flt.q:
        text = flt.q.strip()
        conditions: list[ColumnElement[bool]] = [Molecule.preferred_name.ilike(f"%{text}%")]
        cas = extract_cas(text)
        if cas:
            conditions.append(Molecule.cas == cas)
            conditions.append(
                Molecule.id.in_(select(MoleculeCas.molecule_id).where(MoleculeCas.cas == cas))
            )
        conditions.append(Molecule.iupac_name.ilike(f"%{text}%"))
        stmt = stmt.where(or_(*conditions))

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
