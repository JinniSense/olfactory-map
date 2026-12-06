"""Harvest the odorants PubChem documents an odour for (HSDB annotations).

The upstream flavour libraries the index was built from are food-flavour lists:
they simply do not contain industrial, halogenated or metal-organic odourants. So
the element gaps (Cl, Br, I, Se, P) cannot be closed by curating from memory --
you need a source that says, in writing, what a compound smells like.

PubChem's ``Odor`` annotations are that source. Almost all of them come from the
Hazardous Substances Data Bank (HSDB, US National Library of Medicine, public
domain), which records the odour of ~2,300 substances in free text. This module
turns that pool into a CSV: one row per single-component compound with a real
odour description, plus the vocabulary words we recognised inside the text.
Everything else (odorless entries, salts, unparsable structures, texts like
"mild odor" that name no percept) is dropped and counted, never silently kept.

The pool is a candidate list, not an import order: ``select_elements`` takes a
subset by element, which is how the iodine and selenium gaps were closed without
dragging a thousand pesticides into a flavour index. The full pool is committed,
so that choice stays reversible.
"""

from __future__ import annotations

import csv
import json
import re
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from importlib import import_module
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from ..services.cas import is_provisional, provisional_key
from ..services.descriptors import normalize_term
from ..services.http import USER_AGENT
from ..services.vocabulary import load_vocab
from .pubchem import _usable_title, pick_title

_chem: Any = import_module("rdkit.Chem")

PUG_VIEW = "https://pubchem.ncbi.nlm.nih.gov/rest/pug_view/annotations/heading/JSON"
PUG_REST = "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound"
COMPOUND_URL = "https://pubchem.ncbi.nlm.nih.gov/compound/{cid}"
ODOR_HEADING = "Odor"

# HSDB writes "ODORLESS", "practically odorless", "none"... These are not odours.
# "No appreciable / noticeable / obvious / particular / characteristic odor" says the
# same thing more politely -- ten pesticide entries sat in the pool on that wording --
# while "no objectionable odor" means it does smell, just not badly, and stays.
_ODORLESS = re.compile(
    r"odou?rless|no odou?r|without odou?r|almost no odou?r|\bnone\b|"
    r"no (?:appreciable|noticeable|obvious|particular|characteristic|"
    r"detectable|discernible|distinct) odou?r",
    re.IGNORECASE,
)
_PROPERTY_BATCH = 150
_SYNONYM_BATCH = 100
_RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
_RETRY_ATTEMPTS = 5
_CAS_PATTERN = re.compile(r"^\d{2,7}-\d{2}-\d$")
_SEPARATORS = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True, slots=True)
class OdorAnnotation:
    """One ``Odor`` heading in PubChem: what the curator wrote, and for which CID."""

    cid: int
    name: str
    smell: str
    source: str
    source_url: str
    license_url: str


@dataclass(frozen=True, slots=True)
class Odorant:
    """A candidate: one compound, its structure, its documented smell, our words."""

    cid: int
    name: str
    cas: str | None
    formula: str
    smiles: str
    inchi_key: str
    smell: str
    elements: tuple[str, ...]
    descriptors: tuple[str, ...]

    @property
    def source_url(self) -> str:
        return COMPOUND_URL.format(cid=self.cid)


@dataclass(slots=True)
class HarvestStats:
    annotations: int = 0
    compounds: int = 0
    odorless: int = 0
    multi_component: int = 0
    unparsable: int = 0
    no_structure: int = 0
    with_descriptors: int = 0
    no_cas: int = 0
    cas_by_name: int = 0


def fetch_json(
    url: str,
    data: Mapping[str, object] | None = None,
    *,
    timeout: float = 120.0,
    sleep: Callable[[float], None] = time.sleep,
) -> Any:
    """GET, or POST form data, and decode JSON. Injectable in tests.

    A harvest is a thousand-odd requests, so one transient 502 from PubChem would
    otherwise throw away the whole run. Only a status that means "try again" is
    retried; a 404 is a real answer and is raised at once.
    """
    body = (
        None
        if data is None
        else urlencode({key: str(value) for key, value in data.items()}).encode()
    )
    request = Request(
        url,
        data=body,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    for attempt in range(_RETRY_ATTEMPTS):
        try:
            with urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            if error.code not in _RETRY_STATUS or attempt == _RETRY_ATTEMPTS - 1:
                raise
        except (URLError, TimeoutError):
            if attempt == _RETRY_ATTEMPTS - 1:
                raise
        sleep(min(2**attempt, 30))
    raise AssertionError("unreachable")  # pragma: no cover - loop always returns or raises


def _text_of(block: dict[str, Any]) -> str:
    for markup in block.get("Value", {}).get("StringWithMarkup", ()) or ():
        text = (markup.get("String") or "").strip()
        if text:
            return " ".join(text.split())
    return ""


def parse_annotations(payload: Any) -> list[OdorAnnotation]:
    """Annotations from one PUG-View page, one row per linked CID."""
    rows: list[OdorAnnotation] = []
    for item in payload.get("Annotations", {}).get("Annotation", ()) or ():
        smell = next((text for text in map(_text_of, item.get("Data") or ()) if text), "")
        for cid in (item.get("LinkedRecords") or {}).get("CID") or ():
            rows.append(
                OdorAnnotation(
                    cid=int(cid),
                    name=str(item.get("Name") or ""),
                    smell=smell,
                    source=str(item.get("SourceName") or ""),
                    source_url=str(item.get("URL") or ""),
                    license_url=str(item.get("LicenseURL") or ""),
                )
            )
    return rows


def harvest_annotations(
    *, fetch: Callable[..., Any] | None = None, max_pages: int | None = None
) -> list[OdorAnnotation]:
    """Walk the whole ``Odor`` heading index (three pages of 1,000 today)."""
    get = fetch or fetch_json
    first = get(PUG_VIEW, {"heading": ODOR_HEADING, "heading_type": "Compound", "page": 1})
    total = int(first.get("Annotations", {}).get("TotalPages") or 1)
    if max_pages is not None:
        total = min(total, max_pages)

    rows = parse_annotations(first)
    for page in range(2, total + 1):
        rows.extend(
            parse_annotations(
                get(PUG_VIEW, {"heading": ODOR_HEADING, "heading_type": "Compound", "page": page})
            )
        )
    return rows


def _chunks(values: Sequence[int], size: int) -> Iterable[Sequence[int]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


def fetch_properties(
    cids: Sequence[int], *, fetch: Callable[..., Any] | None = None
) -> dict[int, dict[str, Any]]:
    """Formula, SMILES, InChIKey and title for many CIDs, batched."""
    post = fetch or fetch_json
    found: dict[int, dict[str, Any]] = {}
    for chunk in _chunks(list(cids), _PROPERTY_BATCH):
        payload = post(
            f"{PUG_REST}/cid/property/MolecularFormula,SMILES,InChIKey,Title/JSON",
            {"cid": ",".join(str(cid) for cid in chunk)},
        )
        for item in payload.get("PropertyTable", {}).get("Properties", ()) or ():
            found[int(item["CID"])] = item
    return found


def fetch_synonyms(
    cids: Sequence[int], *, fetch: Callable[..., Any] | None = None
) -> dict[int, tuple[str, ...]]:
    """Every synonym PubChem lists per CID: the registry number *and* a readable name.

    DSSTox and friends write the number as ``CAS-1400-61-9``, so a bare pattern match
    misses exactly the records whose other synonyms are all supplier codes -- which is
    how seven PubChem records of nystatin ended up in the index without a registry
    number and with a 224-character IUPAC title as their only name.
    """
    post = fetch or fetch_json
    found: dict[int, tuple[str, ...]] = {}
    for chunk in _chunks(list(cids), _SYNONYM_BATCH):
        payload = post(
            f"{PUG_REST}/cid/synonyms/JSON", {"cid": ",".join(str(cid) for cid in chunk)}
        )
        for item in payload.get("InformationList", {}).get("Information", ()) or ():
            cid = int(item.get("CID") or 0)
            found[cid] = tuple(str(name) for name in item.get("Synonym", ()) or ())
    return found


def cas_from_synonyms(synonyms: Sequence[str]) -> str | None:
    """The first registry number in the list, with a ``CAS-`` prefix tolerated."""
    for synonym in synonyms:
        candidate = _strip_cas_prefix(synonym)
        if _CAS_PATTERN.match(candidate):
            return candidate
    return None


def fetch_cas(cids: Sequence[int], *, fetch: Callable[..., Any] | None = None) -> dict[int, str]:
    """Registry number per CID, derived from the synonym lists."""
    found: dict[int, str] = {}
    for cid, synonyms in fetch_synonyms(cids, fetch=fetch).items():
        cas = cas_from_synonyms(synonyms)
        if cas is not None:
            found[cid] = cas
    return found


def _strip_cas_prefix(synonym: str) -> str:
    """``CAS-1400-61-9`` -> ``1400-61-9``; anything else is returned unchanged."""
    text = synonym.strip()
    if text[:4].lower() == "cas-":
        return text[4:].strip()
    return text


_TITLE_MAX_LENGTH = 60
_SYSTEMATIC = re.compile(r"[()\[\]=,]")


def _reads_as_a_name(text: str) -> bool:
    """A trade name ("Nystatin"), not a systematic one ("(1S,3R,...)-33-[(2R,...").

    Systematic names are built out of stereo descriptors and brackets; a name people
    write does not need them. This only decides between two usable strings, never
    whether a string is usable at all.
    """
    return not _SYSTEMATIC.search(text)


def display_name(title: str, synonyms: Sequence[str]) -> str:
    """A name a page can show: the title unless it is unusable, else the best synonym.

    Hydrogen sulfide's title is already fine. Nystatin's is a 224-character systematic
    name, and one of these records was titled ``Schembl27414419`` -- a supplier code.
    ``pick_title`` knows which synonyms are names (it drops registry codes and cut-off
    index entries), so it fills in exactly those cases. The titles themselves are kept
    in PubChem order: an abbreviation like "124-TCB" is a synonym of the depositor, not
    the name of the substance.
    """
    cleaned = title.strip()
    if cleaned and _usable_title(cleaned):
        return cleaned
    return pick_title(synonyms) or cleaned


def is_odorless(smell: str) -> bool:
    return bool(_ODORLESS.search(smell))


def elements_of(smiles: str) -> tuple[str, ...]:
    molecule = _chem.MolFromSmiles(smiles) if smiles else None
    if molecule is None:
        return ()
    return tuple(sorted({atom.GetSymbol() for atom in molecule.GetAtoms()}))


def is_multi_component(smiles: str) -> bool:
    molecule = _chem.MolFromSmiles(smiles) if smiles else None
    return molecule is not None and len(_chem.GetMolFrags(molecule)) > 1


@lru_cache(maxsize=1)
def _english_aliases() -> dict[str, str]:
    """normalized English alias -> the way the vocabulary spells it."""
    mapping: dict[str, str] = {}
    for concept in load_vocab():
        for alias in concept.terms.get("en", ()):
            normalized = normalize_term(alias)
            if normalized:
                mapping.setdefault(normalized, alias)
    return mapping


def descriptor_terms(smell: str, *, limit: int = 4) -> tuple[str, ...]:
    """Vocabulary words found in the free-text odour description, in reading order.

    HSDB writes prose ("Pungent, ether-like odor."), so the only honest way to get
    searchable terms is to look for words our own concept vocabulary knows.
    "Ether-like" matches "ether" because punctuation becomes spaces, and a plural
    matches its singular ("amines", "esters", "mercaptans" -- the vocabulary stores
    the word an odour chemist writes, not every inflection HSDB happens to use).
    Text that yields nothing ("MILD ODOR") produces no terms at all -- which is the
    signal that the entry names no percept.
    """
    if not smell:
        return ()
    words = " " + " ".join(part for part in _SEPARATORS.split(smell.lower()) if part) + " "
    found: list[tuple[int, str]] = []
    for normalized, alias in _english_aliases().items():
        if len(normalized) < 3:
            continue
        position = words.find(f" {normalized} ")
        if position < 0 and not normalized.endswith("s"):
            position = words.find(f" {normalized}s ")
        if position >= 0:
            found.append((position, alias))
    found.sort()
    ordered: list[str] = []
    for _position, alias in found:
        if alias not in ordered:
            ordered.append(alias)
    return tuple(ordered[:limit])


def build_odorants(
    annotations: Sequence[OdorAnnotation],
    *,
    properties: dict[int, dict[str, Any]],
    cas_by_cid: dict[int, str],
    synonyms_by_cid: dict[int, tuple[str, ...]] | None = None,
    stats: HarvestStats | None = None,
) -> list[Odorant]:
    """Keep the compounds that have a structure and a smell; count what is dropped."""
    counted = stats if stats is not None else HarvestStats()
    counted.annotations = len(annotations)
    selected: dict[int, Odorant] = {}
    for annotation in annotations:
        if annotation.cid in selected:
            continue
        item = properties.get(annotation.cid)
        if item is None:
            counted.no_structure += 1
            continue
        smiles = str(item.get("SMILES") or "")
        if not smiles or _chem.MolFromSmiles(smiles) is None:
            counted.unparsable += 1
            continue
        if is_odorless(annotation.smell):
            counted.odorless += 1
            continue
        if is_multi_component(smiles):
            counted.multi_component += 1
            continue
        cas = cas_by_cid.get(annotation.cid)
        if cas is None:
            counted.no_cas += 1
        selected[annotation.cid] = Odorant(
            cid=annotation.cid,
            name=display_name(
                str(item.get("Title") or annotation.name),
                (synonyms_by_cid or {}).get(annotation.cid, ()),
            ),
            cas=cas,
            formula=str(item.get("MolecularFormula") or ""),
            smiles=smiles,
            inchi_key=str(item.get("InChIKey") or ""),
            smell=annotation.smell,
            elements=elements_of(smiles),
            descriptors=descriptor_terms(annotation.smell),
        )
    rows = _agree_on_names(list(selected.values()))
    rows = _fill_missing_cas(rows, stats=counted)
    rows.sort(key=lambda row: (row.name.lower(), row.cid))
    counted.compounds = len(rows)
    counted.with_descriptors = sum(1 for row in rows if row.descriptors)
    return rows


def _agree_on_names(rows: list[Odorant]) -> list[Odorant]:
    """Siblings that share a registry number share one name.

    Fifteen PubChem records of nystatin carry CAS 1400-61-9; some are titled with a
    224-character systematic name and others with a supplier code, and the import
    would name the molecule after whichever it saw first. The name most of the group
    agrees on is the one a person would write, so every row in the group takes it.
    """
    counts: dict[str, Counter[str]] = {}
    for row in rows:
        if row.cas and not is_provisional(row.cas):
            counts.setdefault(row.cas, Counter())[row.name] += 1
    agreed = {
        cas: min(
            names.items(), key=lambda item: (-item[1], not _reads_as_a_name(item[0]), len(item[0]))
        )[0]
        for cas, names in counts.items()
        if len(names) > 1
    }
    if not agreed:
        return rows
    return [replace(row, name=agreed[row.cas]) if row.cas in agreed else row for row in rows]


def _fill_missing_cas(rows: list[Odorant], *, stats: HarvestStats) -> list[Odorant]:
    """Give a nameless-registry record the number its namesakes agree on.

    Six PubChem records of ``nystatin`` list the trade name and the structure but no
    registry number; eighteen records of the same name do carry 1400-61-9. Keyed by
    CAS, the six would become six pages of one drug, each titled "CAS 待补". Only an
    unambiguous answer is used: a name that maps to exactly one number across the
    pool. A name seen with two different numbers is left alone, since that is a
    question, not an answer.
    """
    numbers: dict[str, set[str]] = {}
    for row in rows:
        if row.cas and not is_provisional(row.cas):
            numbers.setdefault(_comparable_name(row.name), set()).add(row.cas)
    filled: list[Odorant] = []
    for row in rows:
        if not row.cas or is_provisional(row.cas):
            agreed = numbers.get(_comparable_name(row.name), set())
            if len(agreed) == 1:
                stats.cas_by_name += 1
                filled.append(replace(row, cas=next(iter(agreed))))
                continue
        filled.append(row)
    return filled


def _comparable_name(name: str) -> str:
    """Lowercase, letters and digits only, so "1,2-Diethylbenzene" matches its twin."""
    return "".join(char for char in name.lower() if char.isalnum())


def harvest(
    *,
    fetch: Callable[..., Any] | None = None,
    max_pages: int | None = None,
    stats: HarvestStats | None = None,
) -> list[Odorant]:
    """Download the annotations plus the structure and CAS of every linked compound."""
    counted = stats if stats is not None else HarvestStats()
    annotations = harvest_annotations(fetch=fetch, max_pages=max_pages)
    cids = sorted({annotation.cid for annotation in annotations})
    properties = fetch_properties(cids, fetch=fetch)
    with_structure = [cid for cid in cids if cid in properties]
    synonyms_by_cid = fetch_synonyms(with_structure, fetch=fetch)
    cas_by_cid = {
        cid: cas
        for cid, synonyms in synonyms_by_cid.items()
        if (cas := cas_from_synonyms(synonyms)) is not None
    }
    return build_odorants(
        annotations,
        properties=properties,
        cas_by_cid=cas_by_cid,
        synonyms_by_cid=synonyms_by_cid,
        stats=counted,
    )


FIELDS = (
    "cas",
    "name",
    "descriptors",
    "formula",
    "smiles",
    "inchi_key",
    "elements",
    "smell",
    "cid",
    "source_url",
)

# Provisional keys come from services.cas: the pipeline (which must accept them) and
# the page (which must flag them) both use the same definition.
PROVISIONAL_PREFIX = "cid"


def provisional_cas(cid: int) -> str:
    return provisional_key(cid)


def is_provisional_cas(cas: str | None) -> bool:
    """True when the identifier is a placeholder standing in for a missing CAS."""
    return is_provisional(cas)


def write_csv(path: Path, rows: Sequence[Odorant]) -> None:
    """One row per candidate; ``descriptors`` is the column the ingest adapter reads.

    A compound PubChem gives no CAS number is keyed by ``cid<CID>`` instead of being
    dropped: the record is real, only the registry number is missing, and the index
    marks those pages "CAS 待补" so the correction link can fill it in later.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(FIELDS)
        for row in rows:
            writer.writerow(
                [
                    row.cas or provisional_cas(row.cid),
                    row.name,
                    ", ".join(row.descriptors),
                    row.formula,
                    row.smiles,
                    row.inchi_key,
                    " ".join(row.elements),
                    row.smell,
                    row.cid,
                    row.source_url,
                ]
            )


def select_elements(
    rows: Sequence[Odorant], elements: Iterable[str], *, require_descriptors: bool = True
) -> list[Odorant]:
    """The subset containing any of ``elements``.

    ``require_descriptors`` drops entries whose text names no percept: importing
    them would put a molecule on the site under "no odour words", which is worse
    than leaving it in the candidate file where it can still be inspected.
    """
    wanted = {element.strip().capitalize() for element in elements if element.strip()}
    return [
        row
        for row in rows
        if wanted.intersection(row.elements) and (row.descriptors or not require_descriptors)
    ]


def summarize(rows: Sequence[Odorant]) -> str:
    """Per-element counts: the line that answers "did we miss anything"."""
    counts: dict[str, int] = {}
    for row in rows:
        for symbol in row.elements:
            if symbol in {"C", "H"}:
                continue
            counts[symbol] = counts.get(symbol, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ", ".join(f"{symbol} {count}" for symbol, count in ordered)
