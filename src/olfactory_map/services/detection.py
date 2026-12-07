"""How each molecule can actually be detected, from public datasheets and methods.

The sensor axis of this index is the one that holds measurements somebody made
(``sensors`` / ``sensor_response_curves``). It is empty, and inventing a response
curve for a device nobody has would be the worst thing this project could do. What
*could* be written down without owning hardware is the other half of the question:
which kind of instrument answers for this molecule, over what span, down to what
resolution, and what else sets it off. Those facts come from vendor datasheets
(Alphasense, Figaro, Sensirion, Ion Science, Gastec) and standard methods (NIOSH
NMAM), and every row cites one of them.

The table ships as ``data/detection.csv`` next to the code rather than in the
database: it is knowledge about instruments, not a measurement of one, and it is
the same file a reader can open and check.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "data" / "detection.csv"

# The order a reader thinks in: what a plant actually installs first, then the
# specialised physics, then the methods that only answer in a laboratory.
PRINCIPLE_ORDER = (
    "电化学",
    "催化燃烧（LEL）",
    "NDIR（红外吸收）",
    "半导体（MOS）",
    "PID（光离子）",
    "比色管／纸带",
    "卤素检漏（加热二极管）",
    "金膜富集（CVAAS）",
    "间接（氧/热导）",
    "非化学传感（α 谱）",
    "实验室方法（GC-MS／FTIR）",
)

# Principles that only answer away from the plant: a molecule whose every row is here
# cannot be watched by an instrument on site, which is a different statement from
# "nobody measures it".
LAB_ONLY = frozenset({"实验室方法（GC-MS／FTIR）", "非化学传感（α 谱）"})


@dataclass(frozen=True, slots=True)
class Method:
    """One instrument class, as its datasheet or method describes it."""

    cas: str
    principle: str
    device: str
    span: str
    resolution: str
    interference: str
    note: str
    reference: str


@dataclass(frozen=True, slots=True)
class PrincipleGroup:
    principle: str
    methods: tuple[Method, ...]

    @property
    def count(self) -> int:
        return len(self.methods)

    @property
    def molecules(self) -> int:
        return len({method.cas for method in self.methods})


def _stamp(path: Path) -> tuple[str, float]:
    return (str(path), path.stat().st_mtime if path.is_file() else -1.0)


@lru_cache(maxsize=4)
def _read(stamp: tuple[str, float]) -> tuple[Method, ...]:
    path = Path(stamp[0])
    if stamp[1] < 0 or not path.is_file():
        return ()
    rows = csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig")))
    methods = [
        Method(
            cas=(row.get("cas") or "").strip(),
            principle=(row.get("principle") or "").strip(),
            device=(row.get("device") or "").strip(),
            span=(row.get("span") or "").strip(),
            resolution=(row.get("resolution") or "").strip(),
            interference=(row.get("interference") or "").strip(),
            note=(row.get("note") or "").strip(),
            reference=(row.get("reference") or "").strip(),
        )
        for row in rows
    ]
    return tuple(method for method in methods if method.cas and method.principle)


def load(path: Path | None = None) -> tuple[Method, ...]:
    """Every recorded method, cached until the file changes."""
    target = path or DEFAULT_PATH
    return _read(_stamp(target))


def for_molecule(methods: tuple[Method, ...], cas: str) -> tuple[Method, ...]:
    """The methods that answer for one CAS, most practical first."""
    return tuple(sorted((method for method in methods if method.cas == cas), key=_rank))


def by_principle(methods: tuple[Method, ...]) -> tuple[PrincipleGroup, ...]:
    """Group by instrument class, in the order a plant would consider them."""
    buckets: dict[str, list[Method]] = {}
    for method in methods:
        buckets.setdefault(method.principle, []).append(method)
    groups = [
        PrincipleGroup(
            principle=principle,
            methods=tuple(sorted(entries, key=lambda method: (method.cas, method.device))),
        )
        for principle, entries in buckets.items()
    ]
    groups.sort(key=lambda group: _rank_principle(group.principle))
    return tuple(groups)


def _rank(method: Method) -> tuple[int, str]:
    return (_rank_principle(method.principle), method.device)


def _rank_principle(principle: str) -> int:
    return (
        PRINCIPLE_ORDER.index(principle) if principle in PRINCIPLE_ORDER else len(PRINCIPLE_ORDER)
    )


__all__ = [
    "DEFAULT_PATH",
    "LAB_ONLY",
    "PRINCIPLE_ORDER",
    "Method",
    "PrincipleGroup",
    "by_principle",
    "for_molecule",
    "load",
]
