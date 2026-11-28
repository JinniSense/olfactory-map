"""Human-adjudicated name resolution for ambiguous upstream names.

Different sources reuse one word for different substances ("butanol" is both
1-butanol and 2-butanol on Flavornet). Merging those automatically would corrupt
the index, so the mapping lives in a small, version-controlled CSV:

    raw_name,source_db,cas_number,preferred_name
    butanol,flavornet,71-36-3,1-butanol
    butanol,flavornet,78-92-2,2-butanol

The file is the source of truth and is seeded into ``name_resolutions``; the
ingest pipeline consults it to (a) assign a CAS number to records that only carry
an ambiguous name and (b) replace that ambiguous name with a canonical one.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from importlib import resources

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import NameResolution, Source
from ..services.cas import extract_cas
from ..services.descriptors import normalize_term
from .adapters import ADAPTERS

RESOLUTION_RESOURCE = "name_resolutions.csv"
GLOBAL_SOURCE = "*"


@dataclass(frozen=True, slots=True)
class ResolutionEntry:
    """One row of the adjudication table."""

    raw_name: str
    source_slug: str | None
    cas: str
    preferred_name: str


@dataclass(frozen=True, slots=True)
class ResolutionSeedStats:
    created: int
    updated: int


def canonical_source_slug(value: str) -> str | None:
    """Accept ``flavornet``, ``Flavornet`` or the adapter's display name."""
    text = value.strip()
    if not text:
        return None
    lowered = text.lower()
    for slug, adapter in ADAPTERS.items():
        if slug.lower() == lowered or adapter.name.lower() == lowered:
            return slug
    return lowered


def parse_resolutions(text: str) -> list[ResolutionEntry]:
    """Parse the CSV, dropping invalid rows and collapsing duplicates.

    Rows sharing ``(raw_name, source, cas)`` keep the most complete preferred
    name. Rows sharing ``(raw_name, source)`` but a different CAS are the very
    ambiguity this table exists for, so they are all kept.
    """
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    best: dict[tuple[str, str | None, str], ResolutionEntry] = {}
    for row in reader:
        raw_name = (row.get("raw_name") or "").strip()
        cas = extract_cas(row.get("cas_number"))
        preferred = (row.get("preferred_name") or "").strip()
        if not raw_name or cas is None or not preferred:
            continue
        source_slug = canonical_source_slug(row.get("source_db") or "")
        key = (normalize_term(raw_name), source_slug, cas)
        entry = ResolutionEntry(
            raw_name=raw_name, source_slug=source_slug, cas=cas, preferred_name=preferred
        )
        current = best.get(key)
        if current is None or len(entry.preferred_name) > len(current.preferred_name):
            best[key] = entry
    return list(best.values())


def load_resolutions() -> list[ResolutionEntry]:
    """Read the packaged adjudication table."""
    text = (
        resources.files("olfactory_map.data")
        .joinpath(RESOLUTION_RESOURCE)
        .read_text(encoding="utf-8")
    )
    return parse_resolutions(text)


def seed_resolutions(
    session: Session, entries: Sequence[ResolutionEntry] | None = None
) -> ResolutionSeedStats:
    """Upsert the table into the database. Idempotent."""
    created = 0
    updated = 0
    sources: dict[str, Source] = {}

    for entry in entries if entries is not None else load_resolutions():
        source_id = None
        if entry.source_slug is not None:
            source = sources.get(entry.source_slug)
            if source is None:
                source = session.scalar(select(Source).where(Source.slug == entry.source_slug))
                if source is None:
                    adapter = ADAPTERS.get(entry.source_slug)
                    source = Source(
                        slug=entry.source_slug,
                        name=adapter.name if adapter else entry.source_slug,
                        url=adapter.url if adapter else None,
                        license_note=adapter.license_note if adapter else None,
                    )
                    session.add(source)
                    session.flush()
                sources[entry.source_slug] = source
            source_id = source.id

        key = normalize_term(entry.raw_name)
        existing = session.scalar(
            select(NameResolution).where(
                NameResolution.raw_name_key == key,
                NameResolution.source_id == source_id,
                NameResolution.cas == entry.cas,
            )
        )
        if existing is None:
            session.add(
                NameResolution(
                    raw_name=entry.raw_name,
                    raw_name_key=key,
                    source_id=source_id,
                    cas=entry.cas,
                    preferred_name=entry.preferred_name,
                )
            )
            created += 1
        elif existing.preferred_name != entry.preferred_name:
            existing.preferred_name = entry.preferred_name
            updated += 1

    session.flush()
    return ResolutionSeedStats(created=created, updated=updated)


class NameResolver:
    """Look up adjudicated CAS numbers and preferred names during ingest."""

    def __init__(self, entries: Iterable[ResolutionEntry]) -> None:
        self._by_key: dict[tuple[str, str], list[ResolutionEntry]] = {}
        for entry in entries:
            key = (entry.source_slug or GLOBAL_SOURCE, normalize_term(entry.raw_name))
            self._by_key.setdefault(key, []).append(entry)

    @classmethod
    def from_session(cls, session: Session) -> NameResolver:
        rows = session.scalars(
            select(NameResolution).options(selectinload(NameResolution.source))
        ).all()
        entries = [
            ResolutionEntry(
                raw_name=row.raw_name,
                source_slug=row.source.slug if row.source else None,
                cas=row.cas,
                preferred_name=row.preferred_name,
            )
            for row in rows
        ]
        return cls(entries)

    @property
    def is_empty(self) -> bool:
        return not self._by_key

    def entries_for(self, raw_name: str, source_slug: str | None) -> list[ResolutionEntry]:
        key = normalize_term(raw_name)
        if not key:
            return []
        if source_slug:
            found = self._by_key.get((source_slug, key))
            if found:
                return found
        return self._by_key.get((GLOBAL_SOURCE, key), [])

    def cas_for(self, raw_name: str, source_slug: str | None) -> str | None:
        """Return the CAS only when the name is unambiguous for that source."""
        cas_numbers = {entry.cas for entry in self.entries_for(raw_name, source_slug)}
        return cas_numbers.pop() if len(cas_numbers) == 1 else None

    def preferred_name_for(self, raw_name: str, source_slug: str | None, cas: str) -> str | None:
        for entry in self.entries_for(raw_name, source_slug):
            if entry.cas == cas:
                return entry.preferred_name
        return None


def resolution_rows(session: Session) -> list[Mapping[str, str | None]]:
    """Flat view for the API/CLI: one row per adjudicated name."""
    rows = session.scalars(
        select(NameResolution).order_by(NameResolution.raw_name_key, NameResolution.cas)
    ).all()
    return [
        {
            "raw_name": row.raw_name,
            "source": row.source.slug if row.source else None,
            "cas": row.cas,
            "preferred_name": row.preferred_name,
        }
        for row in rows
    ]
