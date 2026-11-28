"""Which upstream sources exist, and which adapters can load them."""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select

from ...ingest.adapters import adapter_metadata
from ...models import Source
from ..deps import SessionDep
from ..schemas import SourceOut

router = APIRouter(prefix="/sources", tags=["sources"])


@router.get("", response_model=list[SourceOut], summary="Sources already present in the index")
def list_sources(session: SessionDep) -> list[SourceOut]:
    return [
        SourceOut(
            slug=source.slug, name=source.name, url=source.url, license_note=source.license_note
        )
        for source in session.scalars(select(Source).order_by(Source.slug))
    ]


@router.get("/available", response_model=list[SourceOut], summary="Adapters available for ingest")
def list_available_sources() -> list[SourceOut]:
    return [
        SourceOut(
            slug=meta["slug"],
            name=meta["name"],
            url=meta["url"],
            license_note=meta["license_note"],
        )
        for meta in adapter_metadata()
    ]
