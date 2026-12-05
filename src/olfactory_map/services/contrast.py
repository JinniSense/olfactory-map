"""Odour twins that look nothing alike.

The neighbour list answers "what else looks like this". This answers the opposite and
more interesting question: which two molecules a reader would describe with the same
word while their structures have almost nothing in common? A thiol, a pyrazine and an
aldehyde can all reach "roasted" by unrelated chemistry, and that gap is the reason a
cross-source index like this one is worth keeping.

Two rules keep it honest:

* the pair must share an actual descriptor, not merely the concept -- "both are 花香"
  is the claim being illustrated, so the word has to be the same word;
* the score is Morgan/Tanimoto on structure, which says nothing about mechanism. The
  page calls this a reading list, not an explanation.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Descriptor, DescriptorConcept, Molecule, MoleculeDescriptor

_chem: Any = import_module("rdkit.Chem")
_data: Any = import_module("rdkit.DataStructs")
_fingerprints: Any = import_module("rdkit.Chem.rdFingerprintGenerator")

_RADIUS = 2
_BITS = 2048
# One or two members make any pair "the only pair"; a contrast needs a choice.
DEFAULT_MIN_MEMBERS = 3


@dataclass(frozen=True, slots=True)
class Contrast:
    """The least alike pair of molecules that share an odour word."""

    concept: str
    category: str | None
    members: int
    a: str  # CAS
    b: str  # CAS
    score: float  # Tanimoto, 0..1 -- lower is a bigger contrast
    terms: tuple[str, ...]


def contrasts(session: Session, *, min_members: int = DEFAULT_MIN_MEMBERS) -> list[Contrast]:
    """One contrast per concept, most striking first.

    The inputs are handed to a cached pure function rather than cached by database
    state: two runs that differ only inside the same second would otherwise share an
    entry, and the mistake is silent (an empty list, cached).
    """
    members = _members(session)
    words = _words(session)
    return list(_cached(_grouped(members), _word_rows(words), min_members))


def _grouped(
    members: dict[str, tuple[str | None, dict[str, str]]],
) -> tuple[tuple[str, str | None, tuple[tuple[str, str], ...]], ...]:
    return tuple(
        (slug, category, tuple(sorted(by_cas.items())))
        for slug, (category, by_cas) in sorted(members.items())
    )


def _word_rows(words: dict[tuple[str, str], set[str]]) -> tuple[tuple[str, str, str], ...]:
    return tuple(
        sorted((slug, cas, text) for (slug, cas), texts in words.items() for text in texts)
    )


@lru_cache(maxsize=4)
def _cached(
    members: tuple[tuple[str, str | None, tuple[tuple[str, str], ...]], ...],
    word_rows: tuple[tuple[str, str, str], ...],
    min_members: int,
) -> list[Contrast]:
    words: dict[tuple[str, str], set[str]] = defaultdict(set)
    for slug, cas, text in word_rows:
        words[(slug, cas)].add(text)

    generator = _fingerprints.GetMorganGenerator(radius=_RADIUS, fpSize=_BITS)
    prints: dict[str, Any | None] = {}

    def fingerprint(cas: str, smiles: str) -> Any | None:
        if cas not in prints:
            molecule = _chem.MolFromSmiles(smiles)
            prints[cas] = generator.GetFingerprint(molecule) if molecule is not None else None
        return prints[cas]

    found: list[Contrast] = []
    for slug, category, by_cas in members:
        if len(by_cas) < min_members:
            continue
        best: tuple[float, str, str, tuple[str, ...]] | None = None
        ordered = sorted(cas for cas, _smiles in by_cas)
        smiles = dict(by_cas)
        for left_index, left in enumerate(ordered):
            for right in ordered[left_index + 1 :]:
                common = words.get((slug, left), set()) & words.get((slug, right), set())
                if not common:
                    continue  # same concept, different word: a weaker claim, not shown
                left_print, right_print = (
                    fingerprint(left, smiles[left]),
                    fingerprint(right, smiles[right]),
                )
                if left_print is None or right_print is None:
                    continue
                candidate = (
                    float(_data.TanimotoSimilarity(left_print, right_print)),
                    left,
                    right,
                    tuple(sorted(common)),
                )
                if best is None or candidate < best:
                    best = candidate
        if best is None:
            continue
        found.append(
            Contrast(
                concept=slug,
                category=category,
                members=len(by_cas),
                a=best[1],
                b=best[2],
                score=best[0],
                terms=best[3],
            )
        )
    return sorted(found, key=lambda item: (item.score, item.concept))


def _members(session: Session) -> dict[str, tuple[str | None, dict[str, str]]]:
    """``slug -> (category, {cas: smiles})`` for the molecules that have a structure."""
    rows = session.execute(
        select(DescriptorConcept.slug, DescriptorConcept.category, Molecule.cas, Molecule.smiles)
        .join(Descriptor, Descriptor.concept_id == DescriptorConcept.id)
        .join(MoleculeDescriptor, MoleculeDescriptor.descriptor_id == Descriptor.id)
        .join(Molecule, Molecule.id == MoleculeDescriptor.molecule_id)
        .where(Molecule.smiles.is_not(None))
    ).all()
    grouped: dict[str, tuple[str | None, dict[str, str]]] = {}
    for slug, category, cas, smiles in rows:
        if smiles:
            grouped.setdefault(slug, (category, {}))[1][cas] = smiles
    return grouped


def _words(session: Session) -> dict[tuple[str, str], set[str]]:
    """Which words describe each molecule, per concept."""
    table: dict[tuple[str, str], set[str]] = defaultdict(set)
    for slug, cas, text in session.execute(
        select(DescriptorConcept.slug, Molecule.cas, Descriptor.text)
        .join(Descriptor, Descriptor.concept_id == DescriptorConcept.id)
        .join(MoleculeDescriptor, MoleculeDescriptor.descriptor_id == Descriptor.id)
        .join(Molecule, Molecule.id == MoleculeDescriptor.molecule_id)
    ).all():
        table[(slug, cas)].add(text)
    return table
