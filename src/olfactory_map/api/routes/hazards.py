"""The odourless-hazard layer as a list, for a device rather than a reader.

An e-nose target list is a machine input: what to sniff for, how bad it is, and at
what concentration it starts to matter. ``GET /api/v1/hazards`` is the same layer the
``/hazard`` page shows, in the order the page groups it.
"""

from __future__ import annotations

from fastapi import APIRouter

from ...services.hazard import collect
from ..deps import SessionDep
from ..schemas import HazardEntryOut, HazardGroupOut

router = APIRouter(prefix="/hazards", tags=["hazards"])


@router.get("", response_model=list[HazardGroupOut], summary="Odourless molecules that hurt")
def list_hazards(session: SessionDep) -> list[HazardGroupOut]:
    report = collect(session)
    return [
        HazardGroupOut(
            label=group.label,
            count=group.count,
            entries=[
                HazardEntryOut(
                    cas=entry.cas,
                    name=entry.name,
                    zh_name=entry.zh,
                    formula=entry.formula,
                    hazard=entry.label,
                    note=entry.note,
                    url=entry.url,
                    industries=[role for _slug, _name, role in entry.industries],
                )
                for entry in group.entries
            ],
        )
        for group in report.groups
    ]
