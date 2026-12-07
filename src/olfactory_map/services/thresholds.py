"""Whether the smell arrives before the exposure limit does.

For a volatile substance there are two concentrations that matter: the one a person
can smell (HSDB's odour threshold) and the one they are allowed to breathe (the ACGIH
TWA). Their ratio is the whole safety argument for using a nose -- or an e-nose -- as
a warning device. Below 1 the smell is a warning; above 1 the smell is an obituary.

The numbers come from ``data/thresholds.csv``, which ``olfactory-map thresholds``
harvests from PubChem's HSDB annotations. Nothing here is inferred: a compound with
only one of the two numbers gets no verdict.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "data" / "thresholds.csv"

# A factor of three either way is the width of "roughly the same" for numbers that
# were measured by different labs with different panels of noses.
BORDER = 3.0

WARNS = "warns"
BORDERLINE = "borderline"
LATE = "late"

_VERDICT_TEXT = {
    WARNS: "闻得到就还安全",
    BORDERLINE: "阈值与限值同级",
    LATE: "闻到时已经超限",
}


@dataclass(frozen=True, slots=True)
class Reading:
    """The two numbers for one compound, as harvested."""

    cas: str
    odour: float | None
    odour_bound: str  # "gt" when the source says "no odour up to X"
    odour_text: str
    odour_url: str
    limit: float | None
    limit_text: str
    limit_url: str

    @property
    def ratio(self) -> float | None:
        if self.odour is None or self.limit is None or self.limit <= 0:
            return None
        return self.odour / self.limit

    @property
    def verdict(self) -> str | None:
        ratio = self.ratio
        if ratio is None:
            return None
        if ratio <= 1 / BORDER:
            return WARNS
        if ratio <= BORDER:
            return BORDERLINE
        return LATE

    @property
    def verdict_text(self) -> str | None:
        verdict = self.verdict
        return _VERDICT_TEXT[verdict] if verdict else None


@dataclass(frozen=True, slots=True)
class VerdictGroup:
    verdict: str
    label: str
    readings: tuple[Reading, ...]

    @property
    def count(self) -> int:
        return len(self.readings)


def _stamp(path: Path) -> tuple[str, float]:
    return (str(path), path.stat().st_mtime if path.is_file() else -1.0)


@lru_cache(maxsize=4)
def _read(stamp: tuple[str, float]) -> dict[str, Reading]:
    path = Path(stamp[0])
    if stamp[1] < 0 or not path.is_file():
        return {}
    rows = list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"))))

    collected: dict[str, dict[str, tuple[float, str, str, str]]] = {}
    for row in rows:
        try:
            ppm = float(row.get("ppm") or "")
        except ValueError:
            continue
        if ppm <= 0:
            continue
        kind = (row.get("kind") or "").strip()
        if kind not in {"odour", "tlv"}:
            continue
        cas = (row.get("cas") or "").strip()
        current = collected.setdefault(cas, {})
        # Lowest reported wins: the most sensitive nose, the strictest limit.
        if kind not in current or ppm < current[kind][0]:
            current[kind] = (
                ppm,
                (row.get("bound") or "").strip(),
                (row.get("original") or "").strip(),
                (row.get("source_url") or "").strip(),
            )

    readings: dict[str, Reading] = {}
    for cas, kinds in collected.items():
        odour = kinds.get("odour")
        limit = kinds.get("tlv")
        readings[cas] = Reading(
            cas=cas,
            odour=odour[0] if odour else None,
            odour_bound=odour[1] if odour else "",
            odour_text=odour[2] if odour else "",
            odour_url=odour[3] if odour else "",
            limit=limit[0] if limit else None,
            limit_text=limit[2] if limit else "",
            limit_url=limit[3] if limit else "",
        )
    return readings


def load(path: Path | None = None) -> dict[str, Reading]:
    """Every harvested compound, cached until the file changes."""
    return _read(_stamp(path or DEFAULT_PATH))


def reading_for(readings: dict[str, Reading], cas: str) -> Reading | None:
    return readings.get(cas)


def grouped(readings: dict[str, Reading]) -> tuple[VerdictGroup, ...]:
    """Paired readings by verdict, the failures first: that is the interesting end."""
    buckets: dict[str, list[Reading]] = {WARNS: [], BORDERLINE: [], LATE: []}
    for reading in readings.values():
        verdict = reading.verdict
        if verdict is not None:
            buckets[verdict].append(reading)
    groups = []
    for verdict in (LATE, BORDERLINE, WARNS):
        entries = sorted(
            buckets[verdict],
            key=lambda item: -(item.ratio or 0.0) if verdict == LATE else (item.ratio or 0.0),
        )
        groups.append(
            VerdictGroup(verdict=verdict, label=_VERDICT_TEXT[verdict], readings=tuple(entries))
        )
    return tuple(groups)


def counts(readings: dict[str, Reading]) -> dict[str, int]:
    paired = [reading for reading in readings.values() if reading.ratio is not None]
    return {
        "compounds": len(readings),
        "paired": len(paired),
        "odour_only": sum(1 for r in readings.values() if r.odour is not None and r.limit is None),
        "limit_only": sum(1 for r in readings.values() if r.limit is not None and r.odour is None),
        "late": sum(1 for r in paired if r.verdict == LATE),
        "borderline": sum(1 for r in paired if r.verdict == BORDERLINE),
        "warns": sum(1 for r in paired if r.verdict == WARNS),
    }


__all__ = [
    "BORDER",
    "BORDERLINE",
    "DEFAULT_PATH",
    "LATE",
    "WARNS",
    "Reading",
    "VerdictGroup",
    "counts",
    "grouped",
    "load",
    "reading_for",
]
