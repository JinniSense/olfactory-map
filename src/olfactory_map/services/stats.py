"""Aggregate counters for ``GET /stats`` and the CLI ``stats`` command."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    Descriptor,
    DescriptorConcept,
    Molecule,
    MoleculeCas,
    Receptor,
    ReceptorActivity,
    Sensor,
    SensorResponseCurve,
    SensorResponsePoint,
    Source,
    SourceRecord,
)


@dataclass(frozen=True, slots=True)
class SourceCoverage:
    """How many rows a source contributed and how many aligned onto a molecule."""

    slug: str
    name: str
    records: int
    matched: int
    unmatched: int


@dataclass(frozen=True, slots=True)
class IndexStats:
    molecules: int
    source_records: int
    unmatched_records: int
    multi_source_molecules: int
    cas_aliases: int
    descriptors: int
    concepts: int
    sensors: int
    sensor_points: int
    sensor_curves: int
    receptors: int
    receptor_activities: int
    sources: list[SourceCoverage] = field(default_factory=list)


@dataclass(slots=True)
class _Coverage:
    name: str
    records: int = 0
    matched: int = 0


def _count(session: Session, model: type[object]) -> int:
    return int(session.scalar(select(func.count()).select_from(model)) or 0)


def collect_stats(session: Session) -> IndexStats:
    """Snapshot of how much of the cross-source index is populated."""
    coverage: dict[str, _Coverage] = {}
    record_rows = session.execute(
        select(
            Source.slug,
            Source.name,
            func.count(SourceRecord.id),
            func.count(SourceRecord.molecule_id),
        )
        .join(SourceRecord, SourceRecord.source_id == Source.id, isouter=True)
        .group_by(Source.id)
    ).all()
    for slug, name, records, matched in record_rows:
        coverage[str(slug)] = _Coverage(str(name), int(records), int(matched))

    # Sensor exports and receptor pairs are stored as measurements rather than
    # SourceRecord rows, but they are still rows that source contributed.
    point_rows = session.execute(
        select(Source.slug, Source.name, func.count(SensorResponsePoint.id))
        .join(SensorResponsePoint, SensorResponsePoint.source_id == Source.id)
        .group_by(Source.id)
    ).all()
    for slug, name, points in point_rows:
        entry = coverage.setdefault(str(slug), _Coverage(str(name)))
        entry.records += int(points)
        entry.matched += int(points)

    activity_rows = session.execute(
        select(Source.slug, Source.name, func.count(ReceptorActivity.id))
        .join(ReceptorActivity, ReceptorActivity.source_id == Source.id)
        .group_by(Source.id)
    ).all()
    for slug, name, activities in activity_rows:
        entry = coverage.setdefault(str(slug), _Coverage(str(name)))
        entry.records += int(activities)
        entry.matched += int(activities)

    sources = [
        SourceCoverage(
            slug=slug,
            name=entry.name,
            records=entry.records,
            matched=entry.matched,
            unmatched=entry.records - entry.matched,
        )
        for slug, entry in sorted(coverage.items())
    ]

    aligned = (
        select(SourceRecord.molecule_id)
        .where(SourceRecord.molecule_id.is_not(None))
        .group_by(SourceRecord.molecule_id)
        .having(func.count(func.distinct(SourceRecord.source_id)) >= 2)
        .subquery()
    )
    multi_source = int(session.scalar(select(func.count()).select_from(aligned)) or 0)

    return IndexStats(
        molecules=_count(session, Molecule),
        source_records=_count(session, SourceRecord),
        unmatched_records=int(
            session.scalar(
                select(func.count())
                .select_from(SourceRecord)
                .where(SourceRecord.molecule_id.is_(None))
            )
            or 0
        ),
        multi_source_molecules=multi_source,
        cas_aliases=_count(session, MoleculeCas),
        descriptors=_count(session, Descriptor),
        concepts=_count(session, DescriptorConcept),
        sensors=_count(session, Sensor),
        sensor_points=_count(session, SensorResponsePoint),
        sensor_curves=_count(session, SensorResponseCurve),
        receptors=_count(session, Receptor),
        receptor_activities=_count(session, ReceptorActivity),
        sources=sources,
    )
