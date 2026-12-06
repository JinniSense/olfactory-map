"""Structural neighbours: which other indexed molecules look like this one.

Odour is not a function of structure -- that is the whole reason a catalogue like
this one exists -- but "what else looks like this" is the question a reader asks
next, and it is cheap to answer. Morgan fingerprints (radius 2, 2048 bits) compared
with Tanimoto over 846 molecules is a 846x846 matrix that takes well under a second,
so it is computed once per database state and cached in memory rather than stored.

Stereochemistry is off in the fingerprint on purpose: (R)- and (S)-carvone smell of
spearmint and caraway, but structurally they are the same molecule, and a neighbour
list that hid one enantiomer from the other would be lying about the chemistry.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Molecule

# RDKit ships stub files this mypy version cannot parse, so the package is loaded by
# name and stays untyped -- the same trick structures.py uses.
_chem: Any = import_module("rdkit.Chem")
_data: Any = import_module("rdkit.DataStructs")
_fingerprints: Any = import_module("rdkit.Chem.rdFingerprintGenerator")

DEFAULT_LIMIT = 8
_RADIUS = 2
_BITS = 2048


@dataclass(frozen=True, slots=True)
class Neighbour:
    """One row of a molecule's neighbour list."""

    cas: str
    score: float  # Tanimoto similarity, 0..1


def neighbours(session: Session, cas: str, limit: int = DEFAULT_LIMIT) -> list[Neighbour]:
    """The molecules closest to ``cas`` by fingerprint, best first."""
    return _index(session, limit).get(cas, [])


def neighbour_map(session: Session, limit: int = DEFAULT_LIMIT) -> dict[str, list[Neighbour]]:
    """Every molecule's neighbour list, for a page that needs more than one."""
    return _index(session, limit)


def similarities(session: Session, cas: str, others: Iterable[str]) -> dict[str, float]:
    """Tanimoto similarity between ``cas`` and each of ``others``, by fingerprint.

    The neighbour list above stops at the top eight, which is the wrong shape for a
    question like "how similar are these two particular molecules" -- an odour
    neighbour can be the structural opposite of the molecule it is shown beside, and
    that contrast is the point.
    """
    prints = _fingerprints_by_cas(_state_key(session), _smiles(session))
    reference = prints.get(cas)
    if reference is None:
        return {}
    return {
        other: float(_data.TanimotoSimilarity(reference, prints[other]))
        for other in others
        if other in prints
    }


def _index(session: Session, limit: int) -> dict[str, list[Neighbour]]:
    return _cached_index(_state_key(session), _smiles(session), limit)


def _state_key(session: Session) -> str:
    """Identifies the database contents the fingerprints were built from."""
    count, updated = session.execute(
        select(func.count(Molecule.id), func.max(Molecule.updated_at))
    ).one()
    return f"{count}:{updated}"


def _smiles(session: Session) -> tuple[tuple[str, str], ...]:
    rows = session.execute(
        select(Molecule.cas, Molecule.smiles).where(Molecule.smiles.is_not(None))
    ).all()
    return tuple(sorted((cas, smiles) for cas, smiles in rows if smiles))


@lru_cache(maxsize=4)
def _fingerprints_by_cas(key: str, molecules: tuple[tuple[str, str], ...]) -> dict[str, Any]:
    generator = _fingerprints.GetMorganGenerator(radius=_RADIUS, fpSize=_BITS)
    prints: dict[str, Any] = {}
    for cas, smiles in molecules:
        molecule = _chem.MolFromSmiles(smiles)
        if molecule is None:
            continue
        prints[cas] = generator.GetFingerprint(molecule)
    return prints


@lru_cache(maxsize=4)
def _cached_index(
    key: str,
    molecules: tuple[tuple[str, str], ...],
    limit: int,
) -> dict[str, list[Neighbour]]:
    generator = _fingerprints.GetMorganGenerator(radius=_RADIUS, fpSize=_BITS)
    parsed: list[tuple[str, Any]] = []
    for cas, smiles in molecules:
        molecule = _chem.MolFromSmiles(smiles)
        if molecule is None:
            continue
        parsed.append((cas, generator.GetFingerprint(molecule)))
    if not parsed:
        return {}

    prints = [print_ for _, print_ in parsed]
    index: dict[str, list[Neighbour]] = {}
    for position, (cas, fingerprint) in enumerate(parsed):
        scores = _data.BulkTanimotoSimilarity(fingerprint, prints)
        ranked = sorted(
            (
                (other, float(scores[other_position]))
                for other_position, (other, _) in enumerate(parsed)
                if other_position != position and scores[other_position] > 0
            ),
            key=lambda pair: (-pair[1], pair[0]),
        )
        index[cas] = [Neighbour(cas=other, score=score) for other, score in ranked[:limit]]
    return index
