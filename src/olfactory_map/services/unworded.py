"""The upstream records that describe an odour without naming one.

HSDB writes a sentence for every substance it has an odour note for. Most of those
sentences name a percept ("pungent, ether-like"), which the vocabulary can turn into
a searchable word. Some name only an intensity ("mild"), a place-holder
("characteristic") or a verdict ("pleasant"). Those records are in the index -- the
detail page quotes them verbatim -- but they carry no descriptor, and a page that
invented "sweet" out of "pleasant" would be claiming something the source never said.

This module groups them by what they actually say, so the gap is visible instead of
looking like missing work.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Molecule, MoleculeDescriptor, Source, SourceRecord

# Words that carry no percept on their own: they say how much, not what.
INTENSITY = frozenset(
    """mild faint slight weak low little strong very extremely highly moderately moderate
    somewhat persistent transient nonresidual appreciable less above""".split()  # noqa: SIM905 - reads better as a list
)
# A verdict on the smell, not a description of it.
EVALUATION = frozenset(
    """pleasant unpleasant agreeable disagreeable obnoxious offensive repulsive foul
    fragrant aroma nauseating""".split()  # noqa: SIM905 - reads better as a list
)
# "It has the odour it has": a place-holder, and the most common wording of all.
PLACEHOLDER = frozenset(
    """characteristic distinctive distinct peculiar neutral nonspecific specific odorous
    sharply smelling characeteristic""".split()  # noqa: SIM905 - reads better as a list
)
# Filler that says nothing about the smell.
FILLER = frozenset(
    """odor odour odors odours smell smells smelling a an the of and or with to in like
    has have is it its at use end not non usually reminiscent concn ppm than due unless
    impure commercial mixtures solids flakes white light tan pink""".split()  # noqa: SIM905 - reads better as a list
)

CATEGORIES = (
    ("identity", "像某个具体化合物"),
    ("evaluation", "只给了好坏"),
    ("intensity", "只给了强弱"),
    ("placeholder", "说了「有味」，没说是什么味"),
)


@dataclass(frozen=True, slots=True)
class UnwordedMolecule:
    cas: str
    name: str
    zh: str | None
    smell: str


@dataclass(frozen=True, slots=True)
class UnwordedGroup:
    """One wording, and every molecule whose upstream sentence used it."""

    label: str
    category: str
    molecules: tuple[UnwordedMolecule, ...]

    @property
    def count(self) -> int:
        return len(self.molecules)

    @property
    def cas_numbers(self) -> tuple[str, ...]:
        return tuple(molecule.cas for molecule in self.molecules)


@dataclass(frozen=True, slots=True)
class UnwordedReport:
    records: int
    molecules: int
    groups: tuple[UnwordedGroup, ...]

    def of(self, category: str) -> tuple[UnwordedGroup, ...]:
        return tuple(group for group in self.groups if group.category == category)

    def total(self, category: str) -> int:
        return sum(group.count for group in self.of(category))


def _words(text: str) -> tuple[str, ...]:
    # Single letters carry nothing ("31.11 °C" leaves a "c"; "n-butanol" leaves "n").
    return tuple(
        word for word in re.findall(r"[a-z]+", text.lower()) if len(word) > 1 and word not in FILLER
    )


def _category(words: frozenset[str]) -> str:
    if words - INTENSITY - EVALUATION - PLACEHOLDER:
        return "identity"
    if words & EVALUATION:
        return "evaluation"
    if words & INTENSITY:
        return "intensity"
    return "placeholder"


def _key(text: str) -> str:
    """One key per meaning: "Mild odor" and "MILD" are the same sentence."""
    return " ".join(sorted(set(_words(text))))


def collect(session: Session) -> UnwordedReport:
    """Every PubChem odour record whose molecule ended up with no descriptor."""
    source = session.scalar(select(Source).where(Source.slug == "pubchem_odor"))
    if source is None:
        return UnwordedReport(records=0, molecules=0, groups=())
    wordless = (
        select(SourceRecord.molecule_id)
        .join(Molecule, Molecule.id == SourceRecord.molecule_id)
        .where(
            SourceRecord.source_id == source.id,
            ~select(MoleculeDescriptor.id)
            .where(MoleculeDescriptor.molecule_id == Molecule.id)
            .exists(),
        )
        .group_by(SourceRecord.molecule_id)
    )
    rows = session.execute(
        select(SourceRecord, Molecule)
        .join(Molecule, Molecule.id == SourceRecord.molecule_id)
        .where(SourceRecord.source_id == source.id, SourceRecord.molecule_id.in_(wordless))
        .order_by(Molecule.cas)
    ).all()

    buckets: dict[tuple[str, str], list[UnwordedMolecule]] = defaultdict(list)
    seen: set[str] = set()
    for record, molecule in rows:
        if molecule.cas in seen:
            continue
        smell = _smell_of(record)
        if not smell:
            continue
        seen.add(molecule.cas)
        key = _key(smell)
        category = _category(frozenset(_words(smell)))
        buckets[(category, key)].append(
            UnwordedMolecule(
                cas=molecule.cas,
                name=_display_name(molecule),
                zh=_chinese_name(molecule),
                smell=smell,
            )
        )

    groups = [
        UnwordedGroup(label=_label(members), category=category, molecules=tuple(members))
        for (category, _key_text), members in buckets.items()
    ]
    groups.sort(key=lambda group: (-group.count, group.label.lower()))
    return UnwordedReport(records=len(rows), molecules=len(seen), groups=tuple(groups))


def _smell_of(record: SourceRecord) -> str:
    payload = record.payload or {}
    smell = payload.get("smell") if isinstance(payload, dict) else None
    return " ".join(str(smell).split()) if smell else ""


def _display_name(molecule: Molecule) -> str:
    preferred = (molecule.preferred_name or "").strip()
    if preferred and preferred != molecule.cas:
        return preferred
    english = next(
        (name.text for name in molecule.names if name.lang == "en" and name.is_preferred), None
    )
    chinese = _chinese_name(molecule)
    return english or chinese or preferred or molecule.cas


def _chinese_name(molecule: Molecule) -> str | None:
    return next(
        (name.text for name in molecule.names if name.lang == "zh" and name.is_preferred), None
    )


def _label(members: list[UnwordedMolecule]) -> str:
    """The shortest wording in the group, which is also the least cluttered one."""
    return min((molecule.smell for molecule in members), key=lambda text: (len(text), text))
