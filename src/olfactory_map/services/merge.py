"""Merge molecules that are the same substance under several CAS numbers.

PubChem registers some compounds more than once: identical InChIKey, different CAS
numbers (e.g. 103-26-4 and 1754-62-7 for methyl cinnamate). Keeping them as two
molecules splits the descriptor evidence and fakes a name conflict.

A merge is only ever allowed on **identical InChIKey** — never on names. The
surviving molecule keeps the other CAS numbers as aliases, so a lookup by any of
them still resolves, and all records, descriptors and measurements move across.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Molecule, MoleculeCas, MoleculeDescriptor, SourceRecord


@dataclass(frozen=True, slots=True)
class DuplicateGroup:
    """Molecules sharing one InChIKey."""

    inchi_key: str
    cas_numbers: tuple[str, ...]


@dataclass(slots=True)
class MergeResult:
    primary_cas: str
    merged_cas: list[str] = field(default_factory=list)
    records_moved: int = 0
    descriptors_moved: int = 0
    descriptors_dropped: int = 0
    sensor_points_moved: int = 0
    sensor_points_dropped: int = 0
    curves_moved: int = 0
    curves_dropped: int = 0
    activities_moved: int = 0
    activities_dropped: int = 0
    names_moved: int = 0
    names_dropped: int = 0


def cas_sort_key(cas: str) -> tuple[int, int, int]:
    """Numeric CAS ordering; lower numbers are older registrations."""
    parts = cas.split("-")
    try:
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    except (IndexError, ValueError):
        return (10**9, 10**9, 10**9)


def duplicate_groups(session: Session) -> list[DuplicateGroup]:
    """Molecules with the same InChIKey. Molecules without one are never grouped."""
    rows = session.execute(
        select(Molecule.inchi_key, func.count(Molecule.id))
        .where(Molecule.inchi_key.is_not(None))
        .group_by(Molecule.inchi_key)
        .having(func.count(Molecule.id) > 1)
        .order_by(func.count(Molecule.id).desc(), Molecule.inchi_key)
    ).all()
    groups: list[DuplicateGroup] = []
    for inchi_key, _count in rows:
        cas_numbers = session.scalars(
            select(Molecule.cas).where(Molecule.inchi_key == inchi_key).order_by(Molecule.cas)
        ).all()
        groups.append(DuplicateGroup(inchi_key=str(inchi_key), cas_numbers=tuple(cas_numbers)))
    return groups


def choose_primary(session: Session, molecules: list[Molecule]) -> Molecule:
    """Most evidence wins; ties go to the oldest (numerically lowest) CAS number."""
    counts = dict(
        session.execute(
            select(SourceRecord.molecule_id, func.count(SourceRecord.id))
            .where(SourceRecord.molecule_id.in_([m.id for m in molecules]))
            .group_by(SourceRecord.molecule_id)
        ).all()
    )
    return min(molecules, key=lambda m: (-int(counts.get(m.id, 0)), cas_sort_key(m.cas)))


def _merge_children(session: Session, primary: Molecule, duplicate: Molecule) -> MergeResult:
    """Re-point child rows, dropping any that would collide with the primary's own."""
    result = MergeResult(primary_cas=primary.cas)

    seen = {(link.descriptor_id, link.source_id) for link in primary.descriptor_links}
    for link in list(duplicate.descriptor_links):
        key = (link.descriptor_id, link.source_id)
        if key in seen:
            duplicate.descriptor_links.remove(link)  # delete-orphan drops the row
            result.descriptors_dropped += 1
        else:
            link.molecule = primary
            seen.add(key)
            result.descriptors_moved += 1

    seen_points = {(p.sensor_id, p.concentration_ppm) for p in primary.sensor_points}
    for point in list(duplicate.sensor_points):
        point_key = (point.sensor_id, point.concentration_ppm)
        if point_key in seen_points:
            duplicate.sensor_points.remove(point)
            result.sensor_points_dropped += 1
        else:
            point.molecule = primary
            seen_points.add(point_key)
            result.sensor_points_moved += 1

    seen_curves = {(c.sensor_id, c.model) for c in primary.sensor_curves}
    for curve in list(duplicate.sensor_curves):
        curve_key = (curve.sensor_id, curve.model)
        if curve_key in seen_curves:
            duplicate.sensor_curves.remove(curve)
            result.curves_dropped += 1
        else:
            curve.molecule = primary
            seen_curves.add(curve_key)
            result.curves_moved += 1

    seen_activities = {(a.receptor_id, a.assay) for a in primary.receptor_activities}
    for activity in list(duplicate.receptor_activities):
        activity_key = (activity.receptor_id, activity.assay)
        if activity_key in seen_activities:
            duplicate.receptor_activities.remove(activity)
            result.activities_dropped += 1
        else:
            activity.molecule = primary
            seen_activities.add(activity_key)
            result.activities_moved += 1

    # Names are curated, not derived: 茴香烯 and 反式肉桂醛 were added by hand with their
    # provenance, and deleting them with the duplicate would quietly undo that work.
    # A name the primary already has wins; a second *preferred* name in one language
    # is impossible (partial unique index), so it arrives as an alias instead.
    seen_names = {(name.lang, name.text) for name in primary.names}
    preferred_langs = {name.lang for name in primary.names if name.is_preferred}
    for name in list(duplicate.names):
        name_key = (name.lang, name.text)
        if name_key in seen_names:
            duplicate.names.remove(name)
            result.names_dropped += 1
            continue
        if name.is_preferred:
            if name.lang in preferred_langs:
                name.is_preferred = False
            else:
                preferred_langs.add(name.lang)
        name.molecule = primary
        seen_names.add(name_key)
        result.names_moved += 1

    return result


def merge_molecules(session: Session, primary: Molecule, duplicates: list[Molecule]) -> MergeResult:
    """Fold ``duplicates`` into ``primary``; refuses molecules with other structures."""
    result = MergeResult(primary_cas=primary.cas)
    session.flush()

    for duplicate in duplicates:
        if duplicate.id == primary.id:
            continue
        if not duplicate.inchi_key or duplicate.inchi_key != primary.inchi_key:
            raise ValueError(
                f"refusing to merge {primary.cas} with {duplicate.cas}: InChIKeys differ"
            )

        child_result = _merge_children(session, primary, duplicate)
        result.records_moved += child_result.records_moved
        result.descriptors_moved += child_result.descriptors_moved
        result.descriptors_dropped += child_result.descriptors_dropped
        result.sensor_points_moved += child_result.sensor_points_moved
        result.sensor_points_dropped += child_result.sensor_points_dropped
        result.curves_moved += child_result.curves_moved
        result.curves_dropped += child_result.curves_dropped
        result.activities_moved += child_result.activities_moved
        result.activities_dropped += child_result.activities_dropped
        result.names_moved += child_result.names_moved
        result.names_dropped += child_result.names_dropped

        for record in list(duplicate.source_records):
            record.molecule = primary
            result.records_moved += 1

        for alias in list(duplicate.cas_aliases):
            alias.molecule = primary

        session.flush()
        session.add(
            MoleculeCas(
                molecule_id=primary.id,
                cas=duplicate.cas,
                note="merged duplicate registration (same InChIKey)",
            )
        )
        for attribute in ("formula", "molecular_weight", "smiles"):
            if getattr(primary, attribute) is None:
                setattr(primary, attribute, getattr(duplicate, attribute))

        result.merged_cas.append(duplicate.cas)
        session.delete(duplicate)
        session.flush()

    return result


def split_alias(session: Session, cas: str, *, keep_structure: bool = False) -> Molecule:
    """Undo a merge: give an alias CAS its own molecule record again.

    A merge is only as good as the InChIKey behind it, and that key can be wrong
    (a fuzzy PubChem name match, a mis-typed CAS upstream). There has to be a way
    back, or a bad merge is permanent.

    ``keep_structure`` copies the surviving molecule's structure onto the split-off
    record. Only pass it when that structure has been verified for *this* CAS; if
    the structure is what was wrong, leave it off so ``enrich`` starts from nothing
    instead of inheriting the mistake.
    """
    alias = session.scalar(select(MoleculeCas).where(MoleculeCas.cas == cas))
    if alias is None:
        raise ValueError(f"{cas} is not a merged alias")
    primary = alias.molecule
    if primary.cas == cas:
        raise ValueError(f"{cas} is the surviving record, not an alias")

    record = next(
        (row for row in primary.source_records if row.raw_cas == cas or row.external_id == cas),
        None,
    )
    molecule = Molecule(
        cas=cas,
        preferred_name=(record.raw_name if record and record.raw_name else cas),
    )
    if keep_structure:
        for attribute in ("iupac_name", "formula", "molecular_weight", "smiles", "inchi_key"):
            setattr(molecule, attribute, getattr(primary, attribute))
    session.add(molecule)
    session.flush()

    if record is not None:
        record.molecule = molecule

    # Descriptor evidence was merged under one source, so it cannot be attributed
    # back to one row; copying it keeps the split-off molecule whole.
    for link in list(primary.descriptor_links):
        session.add(
            MoleculeDescriptor(
                molecule_id=molecule.id,
                descriptor_id=link.descriptor_id,
                source_id=link.source_id,
                rank=link.rank,
                weight=link.weight,
            )
        )

    session.delete(alias)
    session.flush()
    return molecule


def resolve_cas(session: Session, cas: str) -> Molecule | None:
    """Resolve a CAS number, following the alias table for merged registrations."""
    molecule = session.scalar(select(Molecule).where(Molecule.cas == cas))
    if molecule is not None:
        return molecule
    alias = session.scalar(select(MoleculeCas).where(MoleculeCas.cas == cas))
    return alias.molecule if alias is not None else None


def merge_all_duplicates(session: Session, *, dry_run: bool = False) -> list[MergeResult]:
    """Merge every same-InChIKey group, choosing the primary by evidence and CAS age."""
    results: list[MergeResult] = []
    for group in duplicate_groups(session):
        molecules = list(
            session.scalars(select(Molecule).where(Molecule.inchi_key == group.inchi_key))
        )
        primary = choose_primary(session, molecules)
        others = [molecule for molecule in molecules if molecule.id != primary.id]
        if dry_run:
            results.append(MergeResult(primary_cas=primary.cas, merged_cas=[m.cas for m in others]))
            continue
        results.append(merge_molecules(session, primary, others))
    return results


__all__ = [
    "DuplicateGroup",
    "MergeResult",
    "cas_sort_key",
    "choose_primary",
    "duplicate_groups",
    "merge_all_duplicates",
    "merge_molecules",
    "resolve_cas",
    "split_alias",
]
