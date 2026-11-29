"""PubChem enrichment: fill molecule properties from a CAS number.

A CAS number is looked up as an **exact** synonym, never as a fuzzy name match and
never through the ``RegistryID`` cross-reference. Both of those alternatives earn
almost nothing and cost accuracy:

* PubChem's default name search is fuzzy, so an unknown CAS returns "the closest
  thing" (29354-98-1 came back as 1-hexadecanol);
* the ``RegistryID`` xref is depositor-supplied and is wrong about identity often
  enough to be documented here already (103-26-4 pointed at the cis isomer);
* measured over this index, dropping both would have cost exactly **one** molecule
  out of 859 -- and that one caused the only bad CAS merge.

Requests are throttled and cached on disk so repeated runs stay well inside
PubChem's usage policy (<= 5 requests/second) and work offline after the first pass.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Molecule
from ..services.http import fetch_text

BASE_URL = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
PROPERTIES = "MolecularFormula,MolecularWeight,SMILES,InChIKey,IUPACName"
# Bump when the cached payload gains a field or the lookup rule tightens, so old
# entries get refetched instead of quietly answering for the previous rule.
CACHE_VERSION = 3


@dataclass(frozen=True, slots=True)
class PubChemCompound:
    cid: int
    formula: str | None
    molecular_weight: float | None
    smiles: str | None
    inchi_key: str | None
    iupac_name: str | None


@dataclass(slots=True)
class EnrichStats:
    requested: int = 0
    enriched: int = 0
    already_complete: int = 0
    not_found: int = 0
    failed: int = 0


class PubChemClient:
    """CAS -> compound properties, with an on-disk cache."""

    def __init__(
        self,
        cache_dir: Path | None = None,
        *,
        delay: float = 0.25,
        fetch: Callable[[str], str] | None = None,
    ) -> None:
        self.cache_dir = cache_dir
        self.delay = delay
        self._fetch = fetch or fetch_text
        self._last_request = 0.0

    def lookup(self, cas: str, *, refresh: bool = False) -> PubChemCompound | None:
        if not refresh:
            hit, cached = self._read_cache(cas)
            if hit:
                return cached
        compound = self._lookup_remote(cas)
        self._write_cache(cas, compound)
        return compound

    def _lookup_remote(self, cas: str) -> PubChemCompound | None:
        # Exact synonym match only. ``name_type=complete`` is mandatory: without it
        # PubChem returns the closest fuzzy hit and the molecule silently inherits
        # another substance's structure. No xref fallback either -- see the module
        # docstring for why it is not worth one molecule.
        cids = self._cids(f"{BASE_URL}/compound/name/{quote(cas)}/cids/JSON?name_type=complete")
        if not cids:
            return None
        cid = int(cids[0])
        table = self._get_json(f"{BASE_URL}/compound/cid/{cid}/property/{PROPERTIES}/JSON")
        entries = (table or {}).get("PropertyTable", {}).get("Properties") or [{}]
        entry = entries[0]
        return PubChemCompound(
            cid=cid,
            formula=entry.get("MolecularFormula"),
            molecular_weight=_to_float(entry.get("MolecularWeight")),
            smiles=entry.get("SMILES"),
            inchi_key=entry.get("InChIKey"),
            iupac_name=entry.get("IUPACName"),
        )

    def _cids(self, url: str) -> list[int]:
        payload = self._get_json(url)
        if payload is None:
            return []
        return [int(cid) for cid in payload.get("IdentifierList", {}).get("CID") or []]

    def _get_json(self, url: str) -> dict[str, Any] | None:
        self._throttle()
        try:
            payload = json.loads(self._fetch(url))
        except HTTPError as exc:
            if exc.code == 404:
                return None
            raise
        except json.JSONDecodeError:
            return None
        return payload if isinstance(payload, dict) else None

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request
        if elapsed < self.delay:
            time.sleep(self.delay - elapsed)
        self._last_request = time.monotonic()

    def _cache_path(self, cas: str) -> Path | None:
        if self.cache_dir is None:
            return None
        return self.cache_dir / f"{cas}.json"

    def _read_cache(self, cas: str) -> tuple[bool, PubChemCompound | None]:
        """Return ``(cache_hit, compound)``; a cached miss is a hit with ``None``.

        An entry written by an older cache format is a miss, so a new property is
        picked up instead of coming back empty forever.
        """
        path = self._cache_path(cas)
        if path is None or not path.exists():
            return False, None
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("version") != CACHE_VERSION:
            return False, None
        if not payload.get("cid"):
            return True, None
        props = payload.get("properties") or {}
        return True, PubChemCompound(
            cid=int(payload["cid"]),
            formula=props.get("formula"),
            molecular_weight=_to_float(props.get("molecular_weight")),
            smiles=props.get("smiles"),
            inchi_key=props.get("inchi_key"),
            iupac_name=props.get("iupac_name"),
        )

    def _write_cache(self, cas: str, compound: PubChemCompound | None) -> None:
        path = self._cache_path(cas)
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = {
            "version": CACHE_VERSION,
            "cid": compound.cid if compound else None,
        }
        if compound is not None:
            payload["properties"] = {
                "formula": compound.formula,
                "molecular_weight": compound.molecular_weight,
                "smiles": compound.smiles,
                "inchi_key": compound.inchi_key,
                "iupac_name": compound.iupac_name,
            }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def is_complete(molecule: Molecule) -> bool:
    return bool(molecule.formula and molecule.smiles and molecule.inchi_key and molecule.iupac_name)


def enrich_molecules(
    session: Session,
    client: PubChemClient,
    *,
    cas_numbers: Iterable[str] | None = None,
    limit: int | None = None,
    refresh: bool = False,
) -> EnrichStats:
    """Fill missing formula/SMILES/InChIKey on molecules, keyed by CAS.

    ``refresh=True`` ignores the cache and re-resolves every molecule, which is how
    a stale or wrong CID (PubChem's xref index has a few) gets corrected.
    """
    stats = EnrichStats()
    stmt = select(Molecule).order_by(Molecule.cas)
    if cas_numbers is not None:
        stmt = stmt.where(Molecule.cas.in_(list(cas_numbers)))
    if limit is not None:
        stmt = stmt.limit(limit)

    for molecule in session.scalars(stmt):
        if is_complete(molecule) and not refresh:
            stats.already_complete += 1
            continue
        stats.requested += 1
        try:
            compound = client.lookup(molecule.cas, refresh=refresh)
        except Exception:  # network/HTTP failures must not abort the whole batch
            stats.failed += 1
            continue
        if compound is None:
            stats.not_found += 1
            continue
        if compound.formula:
            molecule.formula = compound.formula
        if compound.molecular_weight:
            molecule.molecular_weight = compound.molecular_weight
        if compound.smiles:
            molecule.smiles = compound.smiles
        if compound.inchi_key:
            molecule.inchi_key = compound.inchi_key
        if compound.iupac_name:
            molecule.iupac_name = compound.iupac_name
        stats.enriched += 1

    session.flush()
    return stats


def _to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
