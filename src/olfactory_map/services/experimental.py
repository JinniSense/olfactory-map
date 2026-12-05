"""Measured ligand coordinates, as written by ``pdb-structures``.

These are the only structures on the site that come from an experiment: an X-ray entry
in the Protein Data Bank shows the molecule as bound inside a protein. They live beside
the database as plain files -- one SDF per molecule plus an index -- because they are
downloaded data, not curated rows, and the static build ships them as they are.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

INDEX_NAME = "INDEX.csv"


@dataclass(frozen=True, slots=True)
class Experimental:
    """One measured conformation, and where it was measured."""

    cas: str
    pdb_id: str
    comp_id: str
    atoms: int


def _stamp(directory: Path) -> tuple[str, float]:
    index = directory / INDEX_NAME
    if not index.is_file():
        return (str(index), -1.0)
    return (str(index), index.stat().st_mtime)


@lru_cache(maxsize=4)
def _index(stamp: tuple[str, float]) -> dict[str, Experimental]:
    path = Path(stamp[0])
    if stamp[1] < 0 or not path.is_file():
        return {}
    rows = csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig")))
    found: dict[str, Experimental] = {}
    for row in rows:
        cas = (row.get("cas") or "").strip()
        pdb_id = (row.get("pdb_id") or "").strip()
        if not cas or not pdb_id:
            continue
        found[cas] = Experimental(
            cas=cas,
            pdb_id=pdb_id,
            comp_id=(row.get("comp_id") or "").strip(),
            atoms=int(row.get("atoms") or 0),
        )
    return found


def index(directory: Path) -> dict[str, Experimental]:
    """``cas -> measured structure``; re-read when the file changes."""
    return _index(_stamp(directory))


def lookup(directory: Path, cas: str) -> Experimental | None:
    return index(directory).get(cas)


def mol_block(directory: Path, cas: str) -> str | None:
    path = directory / f"{cas}.sdf"
    return path.read_text(encoding="utf-8") if path.is_file() else None
