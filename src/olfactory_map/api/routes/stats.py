"""Index coverage statistics."""

from __future__ import annotations

from fastapi import APIRouter

from ...services.stats import collect_stats
from ..deps import SessionDep
from ..schemas import SourceCoverageOut, StatsOut

router = APIRouter(prefix="/stats", tags=["meta"])


@router.get("", response_model=StatsOut, summary="Index coverage snapshot")
def get_stats(session: SessionDep) -> StatsOut:
    stats = collect_stats(session)
    return StatsOut(
        molecules=stats.molecules,
        source_records=stats.source_records,
        unmatched_records=stats.unmatched_records,
        multi_source_molecules=stats.multi_source_molecules,
        cas_aliases=stats.cas_aliases,
        descriptors=stats.descriptors,
        concepts=stats.concepts,
        sensors=stats.sensors,
        sensor_points=stats.sensor_points,
        sensor_curves=stats.sensor_curves,
        receptors=stats.receptors,
        receptor_activities=stats.receptor_activities,
        sources=[
            SourceCoverageOut(
                slug=source.slug,
                name=source.name,
                records=source.records,
                matched=source.matched,
                unmatched=source.unmatched,
            )
            for source in stats.sources
        ],
    )


@router.get(
    "/alignment", response_model=list[SourceCoverageOut], summary="Per-source CAS alignment"
)
def get_alignment(session: SessionDep) -> list[SourceCoverageOut]:
    return [
        SourceCoverageOut(
            slug=source.slug,
            name=source.name,
            records=source.records,
            matched=source.matched,
            unmatched=source.unmatched,
        )
        for source in collect_stats(session).sources
    ]
