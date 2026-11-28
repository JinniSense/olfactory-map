"""Sensor and fitted response-curve endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from ...models import Molecule, Sensor, SensorResponseCurve, SensorResponsePoint
from ...services.cas import extract_cas
from ..deps import SessionDep
from ..schemas import SensorCurveOut, SensorOut

router = APIRouter(tags=["sensors"])


@router.get("/sensors", response_model=list[SensorOut], summary="List instruments/channels")
def list_sensors(session: SessionDep) -> list[SensorOut]:
    point_counts = dict(
        session.execute(
            select(SensorResponsePoint.sensor_id, func.count(SensorResponsePoint.id)).group_by(
                SensorResponsePoint.sensor_id
            )
        ).all()
    )
    curve_counts = dict(
        session.execute(
            select(SensorResponseCurve.sensor_id, func.count(SensorResponseCurve.id)).group_by(
                SensorResponseCurve.sensor_id
            )
        ).all()
    )
    return [
        SensorOut(
            device=sensor.device,
            channel=sensor.channel,
            sensor_type=sensor.sensor_type,
            points=int(point_counts.get(sensor.id, 0)),
            curves=int(curve_counts.get(sensor.id, 0)),
        )
        for sensor in session.scalars(select(Sensor).order_by(Sensor.device, Sensor.channel))
    ]


@router.get("/sensor-curves", response_model=list[SensorCurveOut], summary="Fitted curves")
def list_sensor_curves(
    session: SessionDep,
    cas: str | None = Query(default=None, description="Restrict to one molecule"),
    device: str | None = Query(default=None, description="Restrict to one instrument"),
) -> list[SensorCurveOut]:
    stmt = (
        select(SensorResponseCurve, Sensor, Molecule)
        .join(Sensor, Sensor.id == SensorResponseCurve.sensor_id)
        .join(Molecule, Molecule.id == SensorResponseCurve.molecule_id)
    )
    if cas:
        normalized = extract_cas(cas) or cas.strip()
        stmt = stmt.where(Molecule.cas == normalized)
    if device:
        stmt = stmt.where(Sensor.device == device)
    stmt = stmt.order_by(Sensor.device, Sensor.channel, Molecule.cas)

    return [
        SensorCurveOut(
            device=sensor.device,
            channel=sensor.channel,
            sensor_type=sensor.sensor_type,
            cas=molecule.cas,
            model=curve.model,
            params={str(key): value for key, value in curve.params.items()},
            r2=curve.r2,
            n_points=curve.n_points,
        )
        for curve, sensor, molecule in session.execute(stmt)
    ]
