"""Industries: which molecules a trade actually runs into, and where.

The flavour libraries answer "what does this smell like". They do not answer "why
does a PCB shop smell of hot plastic and vinegar" -- that is a mapping from a
process step to the substances it releases, which is domain knowledge, so it lives
in a reviewed CSV (``data/industries.csv``) with a reference per industry.

Nothing here invents chemistry: a link only exists if the molecule is already in
the index (matched by CAS, including merged alias CAS), and the odour words on the
page still come from the index, not from this file.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import Descriptor, Industry, Molecule, MoleculeDescriptor, MoleculeIndustry
from .merge import resolve_cas
from .structures import heteroatoms

FIELDS = (
    "industry_slug",
    "industry_zh",
    "role",
    "cas",
    "name",
    "note",
    "industry_en",
    "summary",
    "reference",
)


@dataclass(frozen=True, slots=True)
class IndustryRow:
    industry_slug: str
    industry_zh: str
    role: str
    cas: str
    name: str
    note: str
    industry_en: str
    summary: str
    reference: str


@dataclass(slots=True)
class IndustryLoadStats:
    rows: int = 0
    industries: int = 0
    links_created: int = 0
    links_updated: int = 0
    missing_molecules: list[str] = field(default_factory=list)


def read_csv(path: Path) -> list[IndustryRow]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = []
        for raw in reader:
            cas = (raw.get("cas") or "").strip()
            slug = (raw.get("industry_slug") or "").strip()
            if not cas or not slug:
                continue
            rows.append(
                IndustryRow(
                    industry_slug=slug,
                    industry_zh=(raw.get("industry_zh") or slug).strip(),
                    role=(raw.get("role") or "").strip(),
                    cas=cas,
                    name=(raw.get("name") or "").strip(),
                    note=(raw.get("note") or "").strip(),
                    industry_en=(raw.get("industry_en") or "").strip(),
                    summary=(raw.get("summary") or "").strip(),
                    reference=(raw.get("reference") or "").strip(),
                )
            )
    return rows


def load(session: Session, rows: list[IndustryRow]) -> IndustryLoadStats:
    """Upsert industries and their molecule links. Unknown CAS are reported, not invented."""
    stats = IndustryLoadStats(rows=len(rows))
    industries: dict[str, Industry] = {
        industry.slug: industry for industry in session.scalars(select(Industry))
    }
    positions: dict[str, int] = {}

    for row in rows:
        industry = industries.get(row.industry_slug)
        if industry is None:
            industry = Industry(
                slug=row.industry_slug,
                name_zh=row.industry_zh,
                name_en=row.industry_en or None,
                summary=row.summary or None,
                reference=row.reference or None,
            )
            session.add(industry)
            industries[row.industry_slug] = industry
            stats.industries += 1
        else:
            industry.name_zh = row.industry_zh or industry.name_zh
            industry.name_en = row.industry_en or industry.name_en
            industry.summary = row.summary or industry.summary
            industry.reference = row.reference or industry.reference

    session.flush()

    for row in rows:
        industry = industries[row.industry_slug]
        molecule = resolve_cas(session, row.cas)
        if molecule is None:
            stats.missing_molecules.append(row.cas)
            continue
        link = session.scalar(
            select(MoleculeIndustry).where(
                MoleculeIndustry.molecule_id == molecule.id,
                MoleculeIndustry.industry_id == industry.id,
                MoleculeIndustry.role == row.role,
            )
        )
        position = positions.setdefault(row.industry_slug, 0)
        if link is None:
            session.add(
                MoleculeIndustry(
                    molecule_id=molecule.id,
                    industry_id=industry.id,
                    role=row.role,
                    note=row.note or None,
                    position=position,
                )
            )
            stats.links_created += 1
        else:
            link.note = row.note or link.note
            stats.links_updated += 1
        positions[row.industry_slug] = position + 1

    session.flush()
    return stats


@dataclass(frozen=True, slots=True)
class IndustryMolecule:
    cas: str
    name: str
    zh_name: str | None
    # (Chinese concept name, English terms filed under it) -- the page shows both, so a
    # reader who knows "paint" but not 化学 (or the other way round) can still read it.
    descriptor_groups: tuple[tuple[str | None, tuple[str, ...]], ...]
    smell: str | None
    note: str | None
    elements: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class IndustryStep:
    role: str
    molecules: tuple[IndustryMolecule, ...]


@dataclass(frozen=True, slots=True)
class IndustryOverview:
    slug: str
    name_zh: str
    name_en: str | None
    summary: str | None
    reference: str | None
    molecules: int
    steps: int


def _zh_name(molecule: Molecule) -> str | None:
    return next(
        (
            name.text
            for name in molecule.names
            if name.lang == "zh" and name.is_preferred and name.text
        ),
        None,
    )


def _smell(molecule: Molecule) -> str | None:
    for record in molecule.source_records:
        smell = (record.payload or {}).get("smell")
        if smell:
            return str(smell)
    return None


def _descriptor_groups(
    molecule: Molecule,
) -> tuple[tuple[str | None, tuple[str, ...]], ...]:
    """English terms grouped under the Chinese concept name they belong to.

    ``paint`` is filed under 化学 and ``pungent`` under 辛辣, so the page can show
    "化学 paint" instead of a bare English word the Chinese page cannot explain.
    """
    grouped: dict[str | None, set[str]] = {}
    order: list[str | None] = []
    for link in molecule.descriptor_links:
        if link.descriptor.lang != "en":
            continue
        category = link.descriptor.concept.category if link.descriptor.concept else None
        if category not in grouped:
            grouped[category] = set()
            order.append(category)
        grouped[category].add(link.descriptor.text)
    return tuple((category, tuple(sorted(grouped[category]))) for category in order)


def _molecule_links(session: Session) -> list[MoleculeIndustry]:
    return list(
        session.scalars(
            select(MoleculeIndustry).options(
                selectinload(MoleculeIndustry.molecule).selectinload(Molecule.names),
                selectinload(MoleculeIndustry.molecule).selectinload(Molecule.source_records),
                selectinload(MoleculeIndustry.molecule)
                .selectinload(Molecule.descriptor_links)
                .selectinload(MoleculeDescriptor.descriptor)
                .selectinload(Descriptor.concept),
                selectinload(MoleculeIndustry.industry),
            )
        )
    )


def overview(session: Session) -> list[IndustryOverview]:
    """Every industry with how many molecules and process steps it collects."""
    grouped: dict[str, list[MoleculeIndustry]] = {}
    for link in _molecule_links(session):
        grouped.setdefault(link.industry.slug, []).append(link)
    rows = []
    for industry in session.scalars(select(Industry).order_by(Industry.slug)):
        links = grouped.get(industry.slug, [])
        rows.append(
            IndustryOverview(
                slug=industry.slug,
                name_zh=industry.name_zh,
                name_en=industry.name_en,
                summary=industry.summary,
                reference=industry.reference,
                molecules=len({link.molecule_id for link in links}),
                steps=len({link.role for link in links}),
            )
        )
    rows.sort(key=lambda row: (-row.molecules, row.slug))
    return rows


def detail(session: Session, slug: str) -> tuple[Industry, tuple[IndustryStep, ...]] | None:
    """One industry, grouped by process step in file order."""
    industry = session.scalar(select(Industry).where(Industry.slug == slug))
    if industry is None:
        return None
    links = [link for link in _molecule_links(session) if link.industry_id == industry.id]
    links.sort(key=lambda link: (link.position, link.molecule.cas))
    steps: dict[str, list[IndustryMolecule]] = {}
    for link in links:
        molecule = link.molecule
        steps.setdefault(link.role, []).append(
            IndustryMolecule(
                cas=molecule.cas,
                name=molecule.preferred_name,
                zh_name=_zh_name(molecule),
                descriptor_groups=_descriptor_groups(molecule),
                smell=_smell(molecule),
                note=link.note,
                elements=tuple(entry[0] for entry in heteroatoms(molecule.smiles)),
            )
        )
    return industry, tuple(
        IndustryStep(role=role, molecules=tuple(molecules)) for role, molecules in steps.items()
    )


def industries_for(session: Session, molecule_id: int) -> list[tuple[str, str, str]]:
    """(slug, Chinese name, role) for one molecule, for the detail page."""
    links = session.scalars(
        select(MoleculeIndustry)
        .options(selectinload(MoleculeIndustry.industry))
        .where(MoleculeIndustry.molecule_id == molecule_id)
        .order_by(MoleculeIndustry.position)
    )
    return [(link.industry.slug, link.industry.name_zh, link.role) for link in links]
