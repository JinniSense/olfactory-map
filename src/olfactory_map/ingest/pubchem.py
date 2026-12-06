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

import csv
import json
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import Molecule, MoleculeName
from ..services.http import fetch_text
from ..services.zh_names import english_names_for

BASE_URL = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
PROPERTIES = "MolecularFormula,MolecularWeight,SMILES,InChIKey,IUPACName"
# Bump when the cached payload gains a field or the lookup rule tightens, so old
# entries get refetched instead of quietly answering for the previous rule.
CACHE_VERSION = 4


@dataclass(frozen=True, slots=True)
class PubChemCompound:
    cid: int
    formula: str | None
    molecular_weight: float | None
    smiles: str | None
    inchi_key: str | None
    iupac_name: str | None
    title: str | None = None
    synonyms: tuple[str, ...] = ()


@dataclass(slots=True)
class EnrichStats:
    requested: int = 0
    enriched: int = 0
    already_complete: int = 0
    not_found: int = 0
    failed: int = 0
    named: int = 0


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
        synonyms = self._synonyms(cid)
        return PubChemCompound(
            cid=cid,
            formula=entry.get("MolecularFormula"),
            molecular_weight=_to_float(entry.get("MolecularWeight")),
            smiles=entry.get("SMILES"),
            inchi_key=entry.get("InChIKey"),
            iupac_name=entry.get("IUPACName"),
            title=pick_title(synonyms),
            synonyms=synonyms,
        )

    def _synonyms(self, cid: int) -> tuple[str, ...]:
        """PubChem's own names for the compound, in the order it lists them."""
        payload = self._get_json(f"{BASE_URL}/compound/cid/{cid}/synonyms/JSON")
        if payload is None:
            return ()
        entries = (payload.get("InformationList", {}).get("Information") or [{}])[0]
        return tuple(text for text in entries.get("Synonym") or [] if isinstance(text, str))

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
            title=props.get("title"),
            synonyms=tuple(props.get("synonyms") or ()),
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
                "title": compound.title,
                "synonyms": list(compound.synonyms),
            }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def is_complete(molecule: Molecule) -> bool:
    return bool(molecule.formula and molecule.smiles and molecule.inchi_key and molecule.iupac_name)


# PubChem's synonym list opens with the name its depositor gave the compound, which
# is usually the trade or common name ("Anisole", "Dihydrojasmone") and sometimes a
# registry code ("DTXSID9047415", "MFCD00008354"). Only the former is a name a reader
# could search for, so codes are filtered out rather than stored.
_REGISTRY_PREFIXES = (
    "DTXSID",
    "DTXCID",
    "SCHEMBL",
    "AKOS",
    "MFCD",
    "CHEMBL",
    "EINECS",
    "UNII",
    "NSC",
    "BRN",
    "FEMA",
    "RTECS",
    "WLN",
    "ZINC",
    "HSDB",
    "CCRIS",
    "NCGC",
    "NIST",
    "KBIO",
    "STK",
    "MLS",
    "SMR",
    "BSPBIO",
    "SPBIO",
    "BPBIO",
    "HMS",
    "LOPAC",
    "TOCRIS",
    "PRESTWICK",
    "NCI",
    "TOX21",
    "EPA",
    "CAS-",
    "LS-",
    "AB-",
    "ST-",
    "4-04-00",
    "REF CHEM",
    "REFCHEM",
    "CHEBI",
)
_TITLE_MAX_LENGTH = 80


def pick_title(synonyms: Iterable[str], *, preferred: Iterable[str] = ()) -> str | None:
    """The one synonym that reads as a name, preferring the spelling a person uses.

    PubChem's list is ordered by depositor, not by usefulness, so it offers
    "Methoxybenzene" before the trade name "Anisole" and sometimes opens with a
    registry code. ``preferred`` carries the English names this project already
    connects to the molecule's Chinese name (苯甲醚 is anisole), which settles both the
    choice and the spelling whenever the list happens to include them.

    Failing that, the order PubChem gives is kept -- its first synonym is the name the
    depositor chose, which is usually the trade name.
    """
    wanted = {_comparable(name): name for name in preferred if name}
    candidates = [text.strip() for text in synonyms if isinstance(text, str)]
    usable = [text for text in candidates if _usable_title(text)]
    if not usable:
        return None
    for text in usable:
        ours = wanted.get(_comparable(text))
        if ours:
            return _as_written(ours)
    return _as_written(usable[0])


def _comparable(text: str) -> str:
    """Lowercase, letters and digits only -- ``4'-Methoxy-`` matches ``methoxy``."""
    return "".join(char for char in text.lower() if char.isalnum())


_LOWERCASE_START = re.compile(r"^(?:cis|trans|alpha|beta|gamma|delta|epsilon|n|o|m|p)-")


def _as_written(text: str) -> str:
    """Never hand back all capitals or a stray capital in the middle of a word."""
    text = _title_case(text) if text.isupper() else _tidy_caps(text)
    if _LOWERCASE_START.match(text):
        return text  # "trans-2-Octenoic acid", not "Trans-..."
    return text[:1].upper() + text[1:]


_ODD_CAPS = re.compile(r"^(?P<first>[A-Z])(?P<second>[A-Z])(?P<tail>[a-z].*)$")


def _tidy_caps(text: str) -> str:
    """``PEntyl`` -> ``Pentyl``: a stray capital in the middle of a word, not a prefix."""
    match = _ODD_CAPS.match(text)
    if match is None:
        return text
    return match.group("first") + match.group("second").lower() + match.group("tail")


# A name starts with a locant ("1-", "2,4-") or a stereo/Greek prefix before one
# ("trans-2-", "alpha-"), and chemical convention capitalises what follows it.
_HEAD = re.compile(
    r"^(?:(?:cis|trans|alpha|beta|gamma|delta|epsilon)[-\s]|(?:n|o|m|p)-)?(?:\d+(?:,\d+)*[,-])?",
    re.IGNORECASE,
)


def _title_case(text: str) -> str:
    """``ANISOLE`` -> ``Anisole``; ``TRANS-2-OCTENOIC ACID`` -> ``trans-2-Octenoic acid``.

    Only the first word is capitalised: the trade writes "Ethyl vanillin", not
    "Ethyl Vanillin", and a title-cased word is a claim about a name.
    """
    lowered = text.lower()
    match = _HEAD.match(lowered)
    head = match.group(0) if match else ""
    rest = lowered[len(head) :]
    return head + rest[:1].upper() + rest[1:]


def _usable_title(text: str) -> bool:
    if not text or len(text) > _TITLE_MAX_LENGTH:
        return False
    if text.endswith("-"):
        return False  # an index entry cut mid-phrase ("Furanone, dihydro-4-methyl-")
    if text.isdigit():
        return False
    if all(char in "0123456789-" for char in text):
        return False  # a CAS number, not a name
    if sum(char.isalpha() for char in text) < 3:
        return False
    if any(ord(char) > 127 for char in text):
        return False
    upper = text.upper()
    return not any(upper.startswith(prefix) for prefix in _REGISTRY_PREFIXES)


def fill_missing_names(
    session: Session,
    client: PubChemClient,
    *,
    cas_numbers: Iterable[str] | None = None,
    refresh: bool = False,
) -> EnrichStats:
    """Give a molecule PubChem's name where upstream recorded only its CAS.

    The name is stored as an English ``MoleculeName``, never written over
    ``preferred_name``: that field is what upstream said, and this project keeps its
    own additions -- names included -- traceable beside it.
    """
    stats = EnrichStats()
    stmt = (
        select(Molecule).options(selectinload(Molecule.names)).where(Molecule.smiles.is_not(None))
    )
    if cas_numbers is not None:
        stmt = stmt.where(Molecule.cas.in_(list(cas_numbers)))

    for molecule in session.scalars(stmt):
        preferred = (molecule.preferred_name or "").strip()
        if preferred and preferred != molecule.cas:
            continue  # upstream named it; a second opinion would only add noise
        if any(name.lang == "en" for name in molecule.names):
            continue
        stats.requested += 1
        zh = next(
            (name.text for name in molecule.names if name.lang == "zh" and name.is_preferred), None
        )
        try:
            compound = client.lookup(molecule.cas, refresh=refresh)
        except Exception:  # network/HTTP failures must not abort the whole batch
            stats.failed += 1
            continue
        if compound is None:
            stats.not_found += 1
            continue
        # Our own Chinese name for the molecule says which English spelling it should
        # have (苯甲醚 is anisole, not methoxybenzene), so it outranks PubChem's order.
        title = pick_title(compound.synonyms, preferred=english_names_for(zh))
        if not title:
            stats.not_found += 1
            continue
        session.add(
            MoleculeName(
                molecule_id=molecule.id,
                lang="en",
                text=title,
                source="pubchem",
                is_preferred=True,
            )
        )
        stats.named += 1

    session.flush()
    return stats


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


def fill_from_csv(session: Session, path: Path) -> EnrichStats:
    """Fill missing structures from a harvested CSV instead of asking PubChem again.

    The PubChem odour harvest already recorded formula/SMILES/InChIKey for every
    compound it found; a thousand round-trips to fetch the same strings is a waste
    (and PubChem throttles). Unknown CAS are counted, never invented.
    """
    stats = EnrichStats()
    rows = list(csv.DictReader(path.open(encoding="utf-8-sig", newline="")))
    by_cas = {(row.get("cas") or "").strip(): row for row in rows if (row.get("cas") or "").strip()}

    for molecule in session.scalars(select(Molecule).order_by(Molecule.cas)):
        if is_complete(molecule):
            stats.already_complete += 1
            continue
        row = by_cas.get(molecule.cas)
        if row is None:
            stats.not_found += 1
            continue
        stats.requested += 1
        if row.get("formula"):
            molecule.formula = row["formula"]
        if row.get("smiles"):
            molecule.smiles = row["smiles"]
        if row.get("inchi_key"):
            molecule.inchi_key = row["inchi_key"]
        stats.enriched += 1

    session.flush()
    return stats


def _to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
