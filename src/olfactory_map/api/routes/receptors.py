"""Olfactory receptor endpoints: which receptor responds to which molecule."""

from __future__ import annotations

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from ...models import Molecule, Receptor, ReceptorActivity, Source
from ...services.cas import extract_cas
from ..deps import SessionDep
from ..schemas import ReceptorActivityDetailOut, ReceptorOut

router = APIRouter(tags=["receptors"])


@router.get("/receptors", response_model=list[ReceptorOut], summary="Receptors in the index")
def list_receptors(
    session: SessionDep,
    q: str | None = Query(default=None, description="Substring match on the symbol"),
    limit: int = Query(default=200, ge=1, le=2000),
) -> list[ReceptorOut]:
    counts = dict(
        session.execute(
            select(ReceptorActivity.receptor_id, func.count(ReceptorActivity.id)).group_by(
                ReceptorActivity.receptor_id
            )
        ).all()
    )
    stmt = select(Receptor).order_by(Receptor.symbol).limit(limit)
    if q:
        stmt = stmt.where(Receptor.symbol.ilike(f"%{q.strip()}%"))
    return [
        ReceptorOut(
            symbol=receptor.symbol,
            name=receptor.name,
            family=receptor.family,
            species=receptor.species,
            activities=int(counts.get(receptor.id, 0)),
        )
        for receptor in session.scalars(stmt)
    ]


@router.get(
    "/receptor-activities",
    response_model=list[ReceptorActivityDetailOut],
    summary="Receptor–molecule evidence",
)
def list_receptor_activities(
    session: SessionDep,
    receptor: str | None = Query(default=None, description="Receptor symbol, e.g. OR1G1"),
    cas: str | None = Query(default=None, description="Restrict to one molecule"),
    limit: int = Query(default=200, ge=1, le=2000),
) -> list[ReceptorActivityDetailOut]:
    stmt = (
        select(ReceptorActivity, Receptor, Molecule, Source)
        .join(Receptor, Receptor.id == ReceptorActivity.receptor_id)
        .join(Molecule, Molecule.id == ReceptorActivity.molecule_id)
        .join(Source, Source.id == ReceptorActivity.source_id, isouter=True)
        .order_by(Receptor.symbol, Molecule.cas)
        .limit(limit)
    )
    if receptor:
        stmt = stmt.where(Receptor.symbol == receptor.strip())
    if cas:
        stmt = stmt.where(Molecule.cas == (extract_cas(cas) or cas.strip()))

    return [
        ReceptorActivityDetailOut(
            receptor=row_receptor.symbol,
            cas=molecule.cas,
            molecule=molecule.preferred_name,
            assay=activity.assay,
            ec50_um=activity.ec50_um,
            source=source.slug if source else None,
        )
        for activity, row_receptor, molecule, source in session.execute(stmt)
    ]
