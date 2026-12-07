"""Odour thresholds and occupational limits, harvested from PubChem's HSDB annotations.

Two numbers decide whether a nose is a safety instrument. If the concentration you
can smell is below the limit you are allowed to breathe, the smell is a warning; if
it is above, you are over the limit before you notice anything. Both numbers exist as
HSDB annotations on PubChem (``Odor Threshold`` and ``Threshold Limit Values``), in
mixed units and free text, so the work here is harvesting and normalising them to ppm.

This is a harvest, not an opinion: every row keeps the sentence it came from and the
HSDB page it points at. A sentence that states no concentration, or states that there
was no smell up to some level, is kept as no number or as a lower bound -- never as a
point value the source does not support.
"""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .pubchem_odor import fetch_json

PUG_VIEW = "https://pubchem.ncbi.nlm.nih.gov/rest/pug_view/annotations/heading/JSON"
ODOUR_HEADING = "Odor Threshold"
LIMIT_HEADING = "Threshold Limit Values"

# Molar volume of an ideal gas at 25 °C, in litres. ppm = mg/m³ × 24.45 / MW.
MOLAR_VOLUME = 24.45

# Percentages are deliberately absent: HSDB sentences carry population figures
# ("20% of individuals cannot smell it") that look exactly like concentrations, and
# reading one as 10,000 ppm turns a threshold into nonsense.
_UNIT = r"(ppm|ppb|mg/cu\s?m|mg/m\s?[3³]|mg/l|µg/m\s?[3³]|ug/m\s?[3³]|uL/l|µL/L)"
_NUMBER = r"\d+(?:\.\d+)?(?:e-?\d+)?"
_QUANTITY = re.compile(rf"(?P<value>{_NUMBER})\s*(?P<unit>{_UNIT})", re.IGNORECASE)
_RANGE = re.compile(
    rf"(?P<low>{_NUMBER})\s*(?:to|[-–—])\s*(?P<high>{_NUMBER})\s*(?P<unit>{_UNIT})",
    re.IGNORECASE,
)
# "no odor up to 250 ppm" is a lower bound on the threshold, not a threshold.
_LOWER_BOUND = re.compile(
    r"\bno\s+(?:discernible\s+|detectable\s+|appreciable\s+)?(?:odor|odour|smell)\b[^.]{0,60}?"
    r"\bup\s+to\b|\bnot\s+detectable\b[^.]{0,40}?\bup\s+to\b",
    re.IGNORECASE,
)

_SCI_PATTERNS = (
    (re.compile(r"(?<=\d)\s*[x×]\s*10\s*\((-?\d+)\)", re.IGNORECASE), r"e\1"),
    (re.compile(r"(?<=\d)\s*[x×]\s*10\s*\^\s*(-?\d+)", re.IGNORECASE), r"e\1"),
    (re.compile(r"(?<=\d)\s*[x×]\s*10\s*(-\d+)", re.IGNORECASE), r"e\1"),
    (re.compile(r"\b10\s*\^\s*(-?\d+)", re.IGNORECASE), r"1e\1"),
    (re.compile(r"(?<=\d),(?=\d{3}\b)"), ""),
)


@dataclass(frozen=True, slots=True)
class Annotation:
    """One HSDB annotation sentence, and the compounds it is filed under."""

    name: str
    text: str
    url: str
    cids: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Threshold:
    """One normalised number: ``odour`` is what a nose needs, ``tlv`` what it may take.

    ``bound`` is ``"gt"`` when the source only says the smell was absent *up to* that
    concentration -- the threshold is at least this high, which for a warning verdict
    is the worst case anyway.
    """

    cas: str
    kind: str  # "odour" | "tlv"
    ppm: float
    original: str
    source_url: str
    bound: str = ""


def _text_of(item: dict[str, Any]) -> str:
    for block in item.get("Data") or ():
        for markup in (block.get("Value") or {}).get("StringWithMarkup") or ():
            text = " ".join((markup.get("String") or "").split())
            if text:
                return text
    return ""


def parse_annotations(payload: Any) -> list[Annotation]:
    rows: list[Annotation] = []
    for item in (payload.get("Annotations") or {}).get("Annotation") or ():
        text = _text_of(item)
        cids = tuple(int(cid) for cid in ((item.get("LinkedRecords") or {}).get("CID") or ()))
        if not text or not cids:
            continue
        rows.append(
            Annotation(
                name=str(item.get("Name") or ""),
                text=text,
                url=str(item.get("URL") or ""),
                cids=cids,
            )
        )
    return rows


def harvest_annotations(
    heading: str,
    *,
    fetch: Callable[..., Any] | None = None,
    max_pages: int | None = None,
) -> list[Annotation]:
    """Walk every page of one heading index (``Odor Threshold`` has one, TLV five)."""
    get = fetch or fetch_json
    first = get(PUG_VIEW, {"heading": heading, "heading_type": "Compound", "page": 1})
    total = int((first.get("Annotations") or {}).get("TotalPages") or 1)
    if max_pages is not None:
        total = min(total, max_pages)
    rows = parse_annotations(first)
    for page in range(2, total + 1):
        rows.extend(
            parse_annotations(
                get(PUG_VIEW, {"heading": heading, "heading_type": "Compound", "page": page})
            )
        )
    return rows


def normalise(text: str) -> str:
    """Rewrite the ways HSDB writes a number into something ``float()`` can read."""
    cleaned = text.replace("×", "x").replace("−", "-")
    for pattern, replacement in _SCI_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def _numbers(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def to_ppm(value: float, unit: str, molecular_weight: float | None) -> float | None:
    """Normalise one quantity to ppm (v/v at 25 °C); ``None`` when it cannot be."""
    normalised = unit.lower().replace(" ", "")
    if normalised in {"ppm", "ul/l", "µl/l"}:
        return value
    if normalised == "ppb":
        return value / 1000.0
    if not molecular_weight:
        return None
    if normalised == "mg/l":
        milligrams = value * 1000.0  # 1 mg/L = 1000 mg/m³
    elif normalised.startswith("µg") or normalised.startswith("ug"):
        milligrams = value / 1000.0
    else:  # mg/cu m, mg/m3
        milligrams = value
    return milligrams * MOLAR_VOLUME / molecular_weight


def _quantity(
    text: str, molecular_weight: float | None, *, prefer_low: bool
) -> tuple[float, str] | None:
    """The first usable concentration in a sentence, normalised to ppm, and its unit.

    A range is read at its lower end when ``prefer_low`` (a detection threshold is the
    concentration at which somebody first noticed something). Units are tried in order
    of how little they need to assume: a stated ppm beats a mass figure that needs the
    molecular weight, and a water figure is skipped when an air figure exists.
    """
    # "Water: 20 mg/L; air: 13 ppm" is one sentence with two thresholds, and only the
    # second one is about breathing. When the sentence separates media, read the air.
    air = re.search(r"\bair\b", text, re.IGNORECASE)
    # Only a sentence that also talks about water is separating media; anywhere else
    # "in the air" is just prose, and cutting there would throw the number away.
    if air and re.search(r"\bwater\b", text, re.IGNORECASE):
        scoped = normalise(text[air.start() :])
    else:
        scoped = normalise(text)
    matches: list[tuple[float, str]] = []
    for match in _RANGE.finditer(scoped):
        candidate = _numbers(match.group("low" if prefer_low else "high"))
        if candidate is not None:
            matches.append((candidate, match.group("unit")))
    for match in _QUANTITY.finditer(scoped):
        candidate = _numbers(match.group("value"))
        if candidate is not None:
            matches.append((candidate, match.group("unit")))
    priority = ["ppm", "ppb", "ul/l", "µl/l", "mg/cu m", "mg/cum", "mg/m3", "mg/m³"]
    for wanted in priority:
        for value, unit in matches:
            if unit.lower().replace(" ", "") == wanted.replace(" ", ""):
                ppm = to_ppm(value, unit, molecular_weight)
                if ppm is not None and 0 < ppm < 1e6:
                    return ppm, unit.lower().replace(" ", "")
    for value, unit in matches:  # µg/m³ and mg/L last
        ppm = to_ppm(value, unit, molecular_weight)
        if ppm is not None and 0 < ppm < 1e6:
            return ppm, unit.lower().replace(" ", "")
    return None


def odour_threshold(text: str, molecular_weight: float | None = None) -> tuple[float, str] | None:
    """The smell threshold in ppm and its bound (``"gt"`` for "no odour up to X").

    A milligram-per-litre figure is a concentration in water unless the sentence says
    the measurement was in air: hydrazine is filed as "160 mg/L", which read as air
    would be 122,000 ppm -- twelve thousand times its own exposure limit.
    """
    parsed = _quantity(text, molecular_weight, prefer_low=True)
    if parsed is None:
        return None
    ppm, unit = parsed
    if unit == "mg/l" and not re.search(r"\bair\b", text, re.IGNORECASE):
        return None
    return ppm, ("gt" if _LOWER_BOUND.search(text) else "")


def exposure_limit(text: str, molecular_weight: float | None = None) -> float | None:
    """The 8-hour TWA in ppm.

    HSDB files carcinogen classifications under the same heading ("A4: Not
    classifiable..."), and those carry no concentration at all -- which is why a
    sentence with no quantity yields ``None`` rather than a guess.
    """
    if not _QUANTITY.search(normalise(text)) and not _RANGE.search(normalise(text)):
        return None
    parsed = _quantity(text, molecular_weight, prefer_low=True)
    return parsed[0] if parsed else None


def join(
    annotations: Iterable[Annotation],
    kind: str,
    cid_to_cas: dict[int, str],
    weights: dict[str, float | None],
) -> list[Threshold]:
    """One row per annotation that lands on a compound the index knows."""
    rows: list[Threshold] = []
    for annotation in annotations:
        cas = next((cid_to_cas[cid] for cid in annotation.cids if cid in cid_to_cas), None)
        if cas is None:
            continue
        weight = weights.get(cas)
        ppm: float | None
        if kind == "odour":
            parsed = odour_threshold(annotation.text, weight)
            if parsed is None:
                continue
            ppm, bound = parsed
        else:
            ppm = exposure_limit(annotation.text, weight)
            bound = ""
            if ppm is None:
                continue
        rows.append(
            Threshold(
                cas=cas,
                kind=kind,
                ppm=ppm,
                original=annotation.text,
                source_url=annotation.url,
                bound=bound,
            )
        )
    return rows


def build_table(
    session: Any,
    out: Path,
    *,
    cache_dir: Path | None = None,
    refresh: bool = False,
    fetch: Callable[..., Any] | None = None,
) -> dict[str, int]:
    """Harvest both headings, join to the index, and write the CSV.

    Only compounds the index already holds are written: a threshold for a substance
    we cannot name is not useful here, and adding it would quietly grow the index
    through the back door.
    """
    from sqlalchemy import select

    from ..models import Molecule, SourceRecord

    get = fetch or fetch_json
    cache = cache_dir or Path("data/cache/pubchem-limits")
    cache.mkdir(parents=True, exist_ok=True)
    harvested: dict[str, list[Annotation]] = {}
    for heading in (ODOUR_HEADING, LIMIT_HEADING):
        path = cache / f"{heading.lower().replace(' ', '-')}.json"
        if path.is_file() and not refresh:
            payload = json.loads(path.read_text(encoding="utf-8"))
            harvested[heading] = [
                row for page in payload.get("pages", []) for row in parse_annotations(page)
            ]
        else:
            first = get(PUG_VIEW, {"heading": heading, "heading_type": "Compound", "page": 1})
            pages = int((first.get("Annotations") or {}).get("TotalPages") or 1)
            payloads = [first]
            for page in range(2, pages + 1):
                payloads.append(
                    get(PUG_VIEW, {"heading": heading, "heading_type": "Compound", "page": page})
                )
            path.write_text(json.dumps({"pages": payloads}, ensure_ascii=False), encoding="utf-8")
            harvested[heading] = [row for payload in payloads for row in parse_annotations(payload)]

    cid_to_cas: dict[int, str] = {}
    weights: dict[str, float | None] = {}
    for molecule in session.scalars(select(Molecule)):
        weights[molecule.cas] = molecule.molecular_weight
    for record in session.scalars(
        select(SourceRecord).where(SourceRecord.external_id.like("cid%"))
    ):
        molecule = record.molecule
        if molecule is None:
            continue
        digits = record.external_id[3:]
        if digits.isdigit():
            cid_to_cas.setdefault(int(digits), molecule.cas)
    for path in (cache.parent / "pubchem").glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("cid"):
            cid_to_cas.setdefault(int(data["cid"]), path.stem)

    rows = join(harvested[ODOUR_HEADING], "odour", cid_to_cas, weights)
    rows += join(harvested[LIMIT_HEADING], "tlv", cid_to_cas, weights)

    # One number per compound and kind: the lowest reported, which is the one that
    # matters -- the most sensitive nose and the strictest limit.
    best: dict[tuple[str, str], Threshold] = {}
    for row in rows:
        key = (row.cas, row.kind)
        if key not in best or row.ppm < best[key].ppm:
            best[key] = row

    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["cas", "kind", "ppm", "bound", "original", "source_url"])
        for key in sorted(best):
            row = best[key]
            writer.writerow(
                [row.cas, row.kind, f"{row.ppm:.6g}", row.bound, row.original, row.source_url]
            )

    odour_cas = {cas for cas, kind in best if kind == "odour"}
    tlv_cas = {cas for cas, kind in best if kind == "tlv"}
    return {
        "annotations": len(harvested[ODOUR_HEADING]) + len(harvested[LIMIT_HEADING]),
        "rows": len(best),
        "odour": len(odour_cas),
        "tlv": len(tlv_cas),
        "paired": len(odour_cas & tlv_cas),
    }


__all__ = [
    "LIMIT_HEADING",
    "MOLAR_VOLUME",
    "ODOUR_HEADING",
    "Annotation",
    "Threshold",
    "build_table",
    "exposure_limit",
    "harvest_annotations",
    "join",
    "normalise",
    "odour_threshold",
    "parse_annotations",
    "to_ppm",
]
