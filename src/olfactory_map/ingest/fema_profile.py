"""Harvest FEMA's flavour profiles, which PubChem carries as annotations.

PubChem's ``Odor`` heading (HSDB) is prose written for industrial chemicals, and the
flavour libraries say "roast" and stop. FEMA -- the Flavor and Extract Manufacturers
Association -- publishes a short, standardised descriptor list per flavouring
substance ("Cocoa, Coffee, Green, Mocha, Roast" for 2,3,5,6-tetramethylpyrazine),
and PubChem mirrors it under the ``FEMA Flavor Profile`` heading. That is exactly
where the index is thin: the pyrazines, furans and thiols of roasted food.

Two properties make this cheap and honest:

* the heading index endpoint returns the profile text with the linked CIDs, so the
  whole set is a couple of pages of JSON -- no per-compound request;
* the profiles are short lists of percepts, so the same vocabulary filter used for
  HSDB prose (``pubchem_odor.descriptor_terms``) applies unchanged.

Only compounds already in the index are kept: this layer adds words to molecules we
hold, it does not import new substances behind the curators' back.
"""

from __future__ import annotations

import csv
import json
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Molecule
from .pubchem_odor import PUG_VIEW, descriptor_terms, fetch_cas, fetch_json

FEMA_HEADING = "FEMA Flavor Profile"
DEFAULT_PATH = Path("data/fema-profiles.csv")
DEFAULT_CACHE_DIR = Path("data/cache/pubchem")
DEFAULT_CID_CACHE = Path("data/cache/fema/cid-cas.json")
COLUMNS = ("cas", "name", "cid", "descriptors", "profile", "source_url")
_COMPOUND_URL = "https://pubchem.ncbi.nlm.nih.gov/compound/{cid}"


@dataclass(frozen=True, slots=True)
class FemaProfile:
    """One substance's profile, as FEMA wrote it."""

    cid: int
    name: str
    profile: str
    source_url: str


@dataclass(frozen=True, slots=True)
class FemaRow:
    """A profile matched to our index, with the terms the vocabulary recognised."""

    cas: str
    name: str
    cid: int
    descriptors: tuple[str, ...]
    profile: str
    source_url: str


def _profile_text(block: Mapping[str, Any]) -> str:
    for markup in block.get("Value", {}).get("StringWithMarkup", ()) or ():
        text = (markup.get("String") or "").strip()
        if text:
            return " ".join(text.split())
    return ""


def parse_annotations(payload: Any) -> list[FemaProfile]:
    """One row per linked compound; a profile may cover several CIDs."""
    rows: list[FemaProfile] = []
    for item in payload.get("Annotations", {}).get("Annotation", ()) or ():
        profile = next((text for text in map(_profile_text, item.get("Data") or ()) if text), "")
        if not profile:
            continue
        name = str(item.get("Name") or "").strip()
        url = str(item.get("URL") or "").strip()
        for cid in (item.get("LinkedRecords") or {}).get("CID") or ():
            rows.append(FemaProfile(cid=int(cid), name=name, profile=profile, source_url=url))
    return rows


def harvest(
    *, fetch: Callable[..., Any] | None = None, max_pages: int | None = None, delay: float = 0.5
) -> list[FemaProfile]:
    """Walk the whole ``FEMA Flavor Profile`` heading index (two pages today)."""
    get = fetch or fetch_json
    first = get(PUG_VIEW, {"heading": FEMA_HEADING, "heading_type": "Compound", "page": 1})
    total = int(first.get("Annotations", {}).get("TotalPages") or 1)
    if max_pages is not None:
        total = min(total, max_pages)

    rows = parse_annotations(first)
    for page in range(2, total + 1):
        time.sleep(delay)
        rows.extend(
            parse_annotations(
                get(PUG_VIEW, {"heading": FEMA_HEADING, "heading_type": "Compound", "page": page})
            )
        )
    return rows


def cas_by_cid(cache_dir: Path = DEFAULT_CACHE_DIR) -> dict[int, str]:
    """CID -> CAS from the enrich cache, so no extra requests are needed.

    ``enrich`` looks each CAS up in PubChem and stores the CID it found, which is
    exactly the mapping we need to align FEMA's compounds with the index. A cache
    file that will not parse is skipped rather than fatal: the worst case is one
    molecule without FEMA words.
    """
    mapping: dict[int, str] = {}
    if not cache_dir.is_dir():
        return mapping
    for path in sorted(cache_dir.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        cid = payload.get("cid")
        if isinstance(cid, int):
            mapping.setdefault(cid, path.stem)
    return mapping


def resolve_cids(
    cids: Sequence[int],
    *,
    cid_cache: Path = DEFAULT_CID_CACHE,
    fetch: Callable[..., Any] | None = None,
    delay: float = 0.2,
) -> dict[int, str]:
    """CID -> CAS for the compounds the local enrich cache does not know.

    The enrich cache only holds the CIDs of molecules we already had, so FEMA's own
    numbering for the same substance (or a CAS we hold as an alias) is invisible to
    it. PubChem's synonym list closes that gap, and the answer is cached in the
    repository so the next run costs nothing.
    """
    cached: dict[str, str] = {}
    if cid_cache.is_file():
        try:
            cached = {
                str(key): str(value)
                for key, value in json.loads(cid_cache.read_text(encoding="utf-8")).items()
            }
        except (OSError, ValueError):
            cached = {}
    todo = sorted({cid for cid in cids if str(cid) not in cached})
    if todo:
        for cid, cas in fetch_cas(todo, fetch=fetch).items():
            cached[str(cid)] = cas
        cid_cache.parent.mkdir(parents=True, exist_ok=True)
        cid_cache.write_text(json.dumps(cached, indent=0, sort_keys=True), encoding="utf-8")
    wanted = {int(cid) for cid in cids}
    return {int(key): value for key, value in cached.items() if int(key) in wanted}


def build_rows(
    profiles: Iterable[FemaProfile],
    *,
    known: set[str],
    cid_to_cas: Mapping[int, str],
    limit: int = 6,
) -> tuple[list[FemaRow], dict[str, int]]:
    """Keep profiles that belong to a molecule we hold and yield known words.

    One row per CAS: FEMA sometimes lists two names (``BORNYL FORMATE`` and
    ``ISOBORNYL FORMATE``) that PubChem links to a single record, so both land on the
    same CAS. Their words are merged rather than the second profile dropped -- the
    substance smells of both, and dropping it would silently lose half the evidence.
    """
    counts = {"profiles": 0, "not_in_index": 0, "no_words": 0, "rows": 0}
    grouped: dict[str, list[FemaProfile]] = {}
    for profile in profiles:
        counts["profiles"] += 1
        cas = cid_to_cas.get(profile.cid)
        if not cas or cas not in known:
            counts["not_in_index"] += 1
            continue
        grouped.setdefault(cas, []).append(profile)

    rows: list[FemaRow] = []
    for cas, items in grouped.items():
        terms: list[str] = []
        for item in items:
            found = descriptor_terms(item.profile, limit=limit)
            if not found:
                counts["no_words"] += 1
                continue
            terms.extend(term for term in found if term not in terms)
        if not terms:
            continue
        names = list(dict.fromkeys(item.name for item in items if item.name))
        profiles_text = " | ".join(item.profile for item in items)
        rows.append(
            FemaRow(
                cas=cas,
                name=" / ".join(names),
                cid=items[0].cid,
                descriptors=tuple(terms),
                profile=profiles_text,
                source_url=items[0].source_url or _COMPOUND_URL.format(cid=items[0].cid),
            )
        )
    rows.sort(key=lambda row: row.cas)
    counts["rows"] = len(rows)
    return rows, counts


def write_csv(path: Path, rows: Sequence[FemaRow]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(COLUMNS)
        for row in rows:
            writer.writerow(
                (
                    row.cas,
                    row.name,
                    row.cid,
                    "; ".join(row.descriptors),
                    row.profile,
                    row.source_url,
                )
            )


def build_table(
    session: Session,
    out: Path,
    *,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    cid_cache: Path = DEFAULT_CID_CACHE,
    fetch: Callable[..., Any] | None = None,
    max_pages: int | None = None,
    limit: int = 6,
) -> dict[str, int]:
    """Harvest, align with the index, and write the table ``ingest fema`` reads."""
    profiles = harvest(fetch=fetch, max_pages=max_pages)
    known = set(session.scalars(select(Molecule.cas)))
    cid_to_cas = cas_by_cid(cache_dir)
    cid_to_cas.update(
        resolve_cids(
            [profile.cid for profile in profiles if profile.cid not in cid_to_cas],
            cid_cache=cid_cache,
            fetch=fetch,
        )
    )
    rows, counts = build_rows(profiles, known=known, cid_to_cas=cid_to_cas, limit=limit)
    write_csv(out, rows)
    counts["terms"] = len({term for row in rows for term in row.descriptors})
    return counts
