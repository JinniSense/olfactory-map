"""The odourless-hazard layer: gases a nose cannot warn you about.

A gas nobody can smell has to carry its danger next to the name: the whole reason the
index holds it is that neither a nose nor a flavour library will ever mention it. The
label and the sentence live in the source row's payload, so they stay traceable to the
cited record instead of being prose someone typed into a template.

``collect()`` gathers the layer into one report, grouped by how it hurts, because that
is the order a reader of an e-nose target list thinks in: what kills first, then what
merely suffocates.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import Molecule, MoleculeIndustry

# Most lethal first. A label this table does not know still gets its own group, at the
# end, rather than vanishing from the page.
HAZARD_ORDER = ("剧毒", "有毒", "易燃·窒息", "窒息", "放射性")


@dataclass(frozen=True, slots=True)
class Hazard:
    label: str  # 有毒 / 剧毒 / 窒息 / 易燃·窒息 / 放射性
    note: str  # why it hurts, and at what limit


@dataclass(frozen=True, slots=True)
class HazardEntry:
    cas: str
    name: str
    zh: str | None
    formula: str | None
    label: str
    note: str
    url: str | None
    industries: tuple[tuple[str, str, str], ...]  # (slug, Chinese industry name, role)

    @property
    def display_name(self) -> str:
        preferred = (self.name or "").strip()
        return preferred if preferred and preferred != self.cas else (self.zh or self.cas)


@dataclass(frozen=True, slots=True)
class HazardGroup:
    label: str
    entries: tuple[HazardEntry, ...]

    @property
    def count(self) -> int:
        return len(self.entries)


@dataclass(frozen=True, slots=True)
class HazardReport:
    groups: tuple[HazardGroup, ...]
    industries: int  # how many entries also sit on the industry axis

    @property
    def total(self) -> int:
        return sum(group.count for group in self.groups)


def recorded_hazard(molecule: Molecule) -> Hazard | None:
    """The hazard this molecule's records state, or ``None`` when they state none."""
    for record in molecule.source_records:
        payload = record.payload or {}
        label = str(payload.get("hazard") or "").strip()
        if label:
            return Hazard(label=label, note=str(payload.get("note") or "").strip())
    return None


def collect(session: Session) -> HazardReport:
    """Every molecule whose records state a hazard, grouped by how lethal it is."""
    molecules = session.scalars(
        select(Molecule)
        .options(
            selectinload(Molecule.names),
            selectinload(Molecule.source_records),
            selectinload(Molecule.industry_links).selectinload(MoleculeIndustry.industry),
        )
        .order_by(Molecule.cas)
    ).all()

    buckets: dict[str, list[HazardEntry]] = {}
    for molecule in molecules:
        hazard = recorded_hazard(molecule)
        if hazard is None:
            continue
        buckets.setdefault(hazard.label, []).append(_entry(molecule, hazard))

    groups = [
        HazardGroup(label=label, entries=tuple(sorted(entries, key=lambda item: item.cas)))
        for label, entries in buckets.items()
    ]
    groups.sort(key=lambda group: _rank(group.label))
    return HazardReport(
        groups=tuple(groups),
        industries=sum(1 for group in groups for entry in group.entries if entry.industries),
    )


def _rank(label: str) -> int:
    return HAZARD_ORDER.index(label) if label in HAZARD_ORDER else len(HAZARD_ORDER)


def _entry(molecule: Molecule, hazard: Hazard) -> HazardEntry:
    record = next(
        (row for row in molecule.source_records if str((row.payload or {}).get("hazard") or "")),
        None,
    )
    url = str((record.payload or {}).get("source_url") or "") if record else ""
    return HazardEntry(
        cas=molecule.cas,
        name=molecule.preferred_name or molecule.cas,
        zh=_chinese_name(molecule),
        formula=molecule.formula,
        label=hazard.label,
        note=hazard.note,
        url=url or None,
        industries=tuple(
            sorted(
                (
                    (link.industry.slug, link.industry.name_zh, link.role)
                    for link in molecule.industry_links
                    if link.industry is not None
                ),
                key=lambda item: (item[1], item[2]),
            )
        ),
    )


def _chinese_name(molecule: Molecule) -> str | None:
    return next(
        (name.text for name in molecule.names if name.lang == "zh" and name.is_preferred), None
    )


__all__ = [
    "HAZARD_ORDER",
    "Hazard",
    "HazardEntry",
    "HazardGroup",
    "HazardReport",
    "collect",
    "recorded_hazard",
]
