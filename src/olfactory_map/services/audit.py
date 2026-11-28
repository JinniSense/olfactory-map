"""Data quality audit: what failed to align and what the vocabulary still lacks."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..models import Descriptor, Molecule, MoleculeDescriptor, Source, SourceRecord


@dataclass(frozen=True, slots=True)
class UnmatchedRecord:
    source: str
    external_id: str
    name: str | None
    raw_cas: str | None


@dataclass(frozen=True, slots=True)
class ConflictEntry:
    """One CAS number that a conflicting name points at, with its sources."""

    cas: str
    sources: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class NameConflict:
    """One preferred name pointing at several CAS numbers."""

    name: str
    entries: tuple[ConflictEntry, ...]

    @property
    def cas_numbers(self) -> tuple[str, ...]:
        return tuple(entry.cas for entry in self.entries)


@dataclass(frozen=True, slots=True)
class DescriptorGap:
    """A descriptor term with no concept yet (candidate for the vocabulary)."""

    lang: str
    text: str
    molecules: int


@dataclass(frozen=True, slots=True)
class PropertyCoverage:
    total: int
    formula: int
    smiles: int
    inchi_key: int
    complete: int

    @property
    def complete_ratio(self) -> float:
        return self.complete / self.total if self.total else 0.0


@dataclass(frozen=True, slots=True)
class AuditReport:
    unmatched: list[UnmatchedRecord] = field(default_factory=list)
    name_conflicts: list[NameConflict] = field(default_factory=list)
    descriptor_gaps: list[DescriptorGap] = field(default_factory=list)
    coverage: PropertyCoverage = PropertyCoverage(0, 0, 0, 0, 0)


def _unmatched(session: Session, limit: int) -> list[UnmatchedRecord]:
    rows = session.execute(
        select(
            Source.slug,
            SourceRecord.external_id,
            SourceRecord.raw_name,
            SourceRecord.raw_cas,
        )
        .join(Source, Source.id == SourceRecord.source_id)
        .where(SourceRecord.molecule_id.is_(None))
        .order_by(Source.slug, SourceRecord.external_id)
        .limit(limit)
    ).all()
    return [
        UnmatchedRecord(source=slug, external_id=external_id, name=name, raw_cas=raw_cas)
        for slug, external_id, name, raw_cas in rows
    ]


def _name_conflicts(session: Session, limit: int) -> list[NameConflict]:
    lowered = func.lower(Molecule.preferred_name)
    rows = session.execute(
        select(lowered, func.count(Molecule.id))
        .group_by(lowered)
        .having(func.count(Molecule.id) > 1)
        .order_by(func.count(Molecule.id).desc(), lowered)
        .limit(limit)
    ).all()
    conflicts: list[NameConflict] = []
    for name, _count in rows:
        cas_numbers = session.scalars(
            select(Molecule.cas).where(lowered == name).order_by(Molecule.cas)
        ).all()
        source_rows = session.execute(
            select(Molecule.cas, Source.slug)
            .join(SourceRecord, SourceRecord.molecule_id == Molecule.id)
            .join(Source, Source.id == SourceRecord.source_id)
            .where(lowered == name)
            .distinct()
        ).all()
        sources: dict[str, set[str]] = {}
        for cas, slug in source_rows:
            sources.setdefault(str(cas), set()).add(str(slug))
        conflicts.append(
            NameConflict(
                name=str(name),
                entries=tuple(
                    ConflictEntry(cas=cas, sources=tuple(sorted(sources.get(cas, ()))))
                    for cas in cas_numbers
                ),
            )
        )
    return conflicts


def _descriptor_gaps(session: Session, limit: int) -> list[DescriptorGap]:
    usage = func.count(MoleculeDescriptor.id)
    rows = session.execute(
        select(Descriptor.lang, Descriptor.text, usage)
        .join(MoleculeDescriptor, MoleculeDescriptor.descriptor_id == Descriptor.id)
        .where(Descriptor.concept_id.is_(None))
        .group_by(Descriptor.id)
        .order_by(usage.desc(), Descriptor.text)
        .limit(limit)
    ).all()
    return [DescriptorGap(lang=lang, text=text, molecules=int(count)) for lang, text, count in rows]


def _coverage(session: Session) -> PropertyCoverage:
    complete_expr = func.sum(
        case(
            (
                Molecule.formula.is_not(None)
                & Molecule.smiles.is_not(None)
                & Molecule.inchi_key.is_not(None),
                1,
            ),
            else_=0,
        )
    )
    row = session.execute(
        select(
            func.count(Molecule.id),
            func.count(Molecule.formula),
            func.count(Molecule.smiles),
            func.count(Molecule.inchi_key),
            complete_expr,
        )
    ).one()
    total, formula, smiles, inchi_key, complete = row
    return PropertyCoverage(
        total=int(total or 0),
        formula=int(formula or 0),
        smiles=int(smiles or 0),
        inchi_key=int(inchi_key or 0),
        complete=int(complete or 0),
    )


def audit(
    session: Session,
    *,
    limit: int = 20,
) -> AuditReport:
    """Collect the three signals that tell us whether the index is healthy."""
    return AuditReport(
        unmatched=_unmatched(session, limit),
        name_conflicts=_name_conflicts(session, limit),
        descriptor_gaps=_descriptor_gaps(session, limit),
        coverage=_coverage(session),
    )
