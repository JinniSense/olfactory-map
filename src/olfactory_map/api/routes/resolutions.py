"""Human-adjudicated name resolutions (the ambiguity table)."""

from __future__ import annotations

from fastapi import APIRouter

from ...ingest.resolutions import resolution_rows
from ..deps import SessionDep
from ..schemas import NameResolutionOut

router = APIRouter(prefix="/name-resolutions", tags=["normalization"])


@router.get(
    "",
    response_model=list[NameResolutionOut],
    summary="Ambiguous upstream names and their adjudicated CAS numbers",
)
def list_resolutions(session: SessionDep) -> list[NameResolutionOut]:
    return [NameResolutionOut.model_validate(row) for row in resolution_rows(session)]
