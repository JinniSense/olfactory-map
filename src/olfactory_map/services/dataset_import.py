"""Rebuild an index from the citable data package.

Two things need this. A contributor who clones the repository should not have to
re-scrape five upstream sites to see the site; and the deployment job has no database
at all, so it rebuilds one from the CSVs committed under ``data/dataset`` before
rendering. Everything read here is something the project publishes anyway.

What it cannot restore: the raw upstream rows (``payload``) are deliberately left out
of the package, so ``source_records.payload`` comes back empty. Everything the pages
show -- alignment, names, terms, evidence -- is here.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    Descriptor,
    DescriptorConcept,
    Industry,
    Molecule,
    MoleculeCas,
    MoleculeDescriptor,
    MoleculeIndustry,
    MoleculeName,
    Receptor,
    ReceptorActivity,
    Source,
    SourceRecord,
)
from .dataset import (
    CONCEPTS,
    INDUSTRIES,
    INDUSTRY_LINKS,
    MOLECULES,
    NAMES_ZH,
    ODOR,
    RECEPTORS,
    RECORDS,
    SOURCES,
)
from .descriptors import normalize_term


@dataclass(slots=True)
class DatasetImportStats:
    sources: int = 0
    molecules: int = 0
    cas_aliases: int = 0
    names: int = 0
    en_names: int = 0
    concepts: int = 0
    descriptors: int = 0
    descriptor_links: int = 0
    receptors: int = 0
    activities: int = 0
    records: int = 0
    industries: int = 0
    industry_links: int = 0

    def describe(self) -> str:
        return " ".join(f"{key}={value}" for key, value in self.as_dict().items())

    def as_dict(self) -> dict[str, int]:
        return {
            "sources": self.sources,
            "molecules": self.molecules,
            "cas_aliases": self.cas_aliases,
            "names": self.names,
            "en_names": self.en_names,
            "concepts": self.concepts,
            "descriptors": self.descriptors,
            "descriptor_links": self.descriptor_links,
            "receptors": self.receptors,
            "activities": self.activities,
            "records": self.records,
            "industries": self.industries,
            "industry_links": self.industry_links,
        }


def import_dataset(session: Session, folder: Path) -> DatasetImportStats:
    """Load the CSVs in ``folder`` into an empty (or partly filled) database."""
    stats = DatasetImportStats()
    sources = _sources(session, _rows(folder / SOURCES), stats)
    molecules = _molecules(session, _rows(folder / MOLECULES), stats)
    _cas_aliases(session, _rows(folder / MOLECULES), molecules, stats)
    _english_names(session, _rows(folder / MOLECULES), molecules, stats)
    _names(session, _rows(folder / NAMES_ZH), molecules, stats)
    descriptors = _descriptors(session, _rows(folder / CONCEPTS), stats)
    _descriptor_links(session, _rows(folder / ODOR), molecules, descriptors, sources, stats)
    _evidence(session, _rows(folder / RECEPTORS), molecules, sources, stats)
    _records(session, _rows(folder / RECORDS), molecules, sources, stats)
    _industries(session, _optional_rows(folder / INDUSTRIES), stats)
    _industry_links(session, _optional_rows(folder / INDUSTRY_LINKS), molecules, stats)
    session.flush()
    return stats


def _optional_rows(path: Path) -> list[dict[str, str]]:
    """Rows from a file an older package may not have (industries arrived last)."""
    return _rows(path) if path.is_file() else []


def _industries(
    session: Session, rows: list[dict[str, str]], stats: DatasetImportStats
) -> dict[str, Industry]:
    known = {industry.slug: industry for industry in session.scalars(select(Industry))}
    for row in rows:
        slug = (row.get("slug") or "").strip()
        if not slug:
            continue
        industry = known.get(slug)
        if industry is None:
            industry = Industry(
                slug=slug,
                name_zh=(row.get("name_zh") or slug).strip(),
                name_en=(row.get("name_en") or "").strip() or None,
                summary=(row.get("summary") or "").strip() or None,
                reference=(row.get("reference") or "").strip() or None,
            )
            session.add(industry)
            known[slug] = industry
            stats.industries += 1
        else:
            industry.name_zh = (row.get("name_zh") or industry.name_zh).strip()
            industry.name_en = (row.get("name_en") or "").strip() or industry.name_en
            industry.summary = (row.get("summary") or "").strip() or industry.summary
            industry.reference = (row.get("reference") or "").strip() or industry.reference
    session.flush()
    return known


def _industry_links(
    session: Session,
    rows: list[dict[str, str]],
    molecules: dict[str, Molecule],
    stats: DatasetImportStats,
) -> None:
    industries = {industry.slug: industry for industry in session.scalars(select(Industry))}
    existing = {
        (link.molecule_id, link.industry_id, link.role)
        for link in session.scalars(select(MoleculeIndustry))
    }
    for row in rows:
        industry = industries.get((row.get("industry_slug") or "").strip())
        molecule = molecules.get((row.get("cas") or "").strip())
        if industry is None or molecule is None:
            continue
        role = (row.get("role") or "").strip()
        if (molecule.id, industry.id, role) in existing:
            continue
        session.add(
            MoleculeIndustry(
                molecule_id=molecule.id,
                industry_id=industry.id,
                role=role,
                note=(row.get("note") or "").strip() or None,
                position=_int(row.get("position") or "0") or 0,
            )
        )
        stats.industry_links += 1


def _rows(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"{path} is missing; point this at a data package")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _float(value: str) -> float | None:
    text = (value or "").strip()
    return float(text) if text else None


def _int(value: str) -> int | None:
    text = (value or "").strip()
    return int(text) if text else None


def _sources(
    session: Session, rows: list[dict[str, str]], stats: DatasetImportStats
) -> dict[str, Source]:
    known = {source.slug: source for source in session.scalars(select(Source))}
    for row in rows:
        slug = row["slug"].strip()
        if not slug:
            continue
        source = known.get(slug)
        if source is None:
            source = Source(slug=slug, name=row["name"] or slug)
            session.add(source)
            known[slug] = source
            stats.sources += 1
        source.name = row["name"] or source.name
        source.url = row["url"] or None
        source.license_note = row["license_note"] or None
    session.flush()
    return known


def _molecules(
    session: Session, rows: list[dict[str, str]], stats: DatasetImportStats
) -> dict[str, Molecule]:
    known = {molecule.cas: molecule for molecule in session.scalars(select(Molecule))}
    for row in rows:
        cas = row["cas"].strip()
        if not cas:
            continue
        molecule = known.get(cas)
        if molecule is None:
            molecule = Molecule(cas=cas, preferred_name=row["preferred_name"] or cas)
            session.add(molecule)
            known[cas] = molecule
            stats.molecules += 1
        molecule.preferred_name = row["preferred_name"] or molecule.preferred_name
        molecule.iupac_name = row["iupac_name"] or None
        molecule.formula = row["formula"] or None
        molecule.molecular_weight = _float(row["molecular_weight"])
        molecule.smiles = row["smiles"] or None
        molecule.inchi_key = row["inchi_key"] or None
    session.flush()
    return known


def _cas_aliases(
    session: Session,
    rows: list[dict[str, str]],
    molecules: dict[str, Molecule],
    stats: DatasetImportStats,
) -> None:
    known = {alias.cas for alias in session.scalars(select(MoleculeCas))}
    for row in rows:
        molecule = molecules.get(row["cas"].strip())
        if molecule is None:
            continue
        for alias in _split(row.get("cas_aliases", "")):
            if alias in known:
                continue
            session.add(MoleculeCas(molecule_id=molecule.id, cas=alias))
            known.add(alias)
            stats.cas_aliases += 1


def _english_names(
    session: Session,
    rows: list[dict[str, str]],
    molecules: dict[str, Molecule],
    stats: DatasetImportStats,
) -> None:
    """Restore the English name recorded for molecules upstream left as a bare CAS."""
    taken = {
        name.molecule_id
        for name in session.scalars(select(MoleculeName))
        if name.lang == "en" and name.is_preferred
    }
    for row in rows:
        molecule = molecules.get(row["cas"].strip())
        if molecule is None or not (row.get("en_name") or "").strip():
            continue
        if molecule.id in taken:
            continue
        session.add(
            MoleculeName(
                molecule_id=molecule.id,
                lang="en",
                text=row["en_name"].strip(),
                source="pubchem",
                is_preferred=True,
            )
        )
        taken.add(molecule.id)
        stats.en_names += 1


def _names(
    session: Session,
    rows: list[dict[str, str]],
    molecules: dict[str, Molecule],
    stats: DatasetImportStats,
) -> None:
    existing = {
        (name.molecule_id, name.lang, name.text) for name in session.scalars(select(MoleculeName))
    }
    for row in rows:
        molecule = molecules.get(row["cas"].strip())
        if molecule is None or not row["name"].strip():
            continue
        key = (molecule.id, "zh", row["name"])
        if key in existing:
            continue
        session.add(
            MoleculeName(
                molecule_id=molecule.id,
                lang="zh",
                text=row["name"],
                source=row["provenance"] or "review",
                note=row["note"] or None,
                is_preferred=row["kind"].strip() == "preferred",
            )
        )
        existing.add(key)
        stats.names += 1


def _descriptors(
    session: Session, rows: list[dict[str, str]], stats: DatasetImportStats
) -> dict[tuple[str, str], Descriptor]:
    """Every (lang, normalized) term the package knows, filed under its concept."""
    concepts = {concept.slug: concept for concept in session.scalars(select(DescriptorConcept))}
    for row in rows:
        slug = row["concept"].strip()
        if not slug or slug in concepts:
            continue
        concept = DescriptorConcept(slug=slug, category=row["category"] or None)
        session.add(concept)
        concepts[slug] = concept
        stats.concepts += 1
    session.flush()

    known = {(item.lang, item.normalized): item for item in session.scalars(select(Descriptor))}
    for row in rows:
        filed_under = concepts.get(row["concept"].strip())
        for text in _split(row["terms"]):
            _descriptor(session, known, text, row["lang"], concept=filed_under, stats=stats)
    return known


def _descriptor(
    session: Session,
    known: dict[tuple[str, str], Descriptor],
    text: str,
    lang: str,
    *,
    concept: DescriptorConcept | None,
    stats: DatasetImportStats,
) -> Descriptor | None:
    if not text or not lang:
        return None
    key = (lang, normalize_term(text))
    descriptor = known.get(key)
    if descriptor is None:
        descriptor = Descriptor(lang=lang, text=text, normalized=key[1], concept=concept)
        session.add(descriptor)
        known[key] = descriptor
        stats.descriptors += 1
    elif descriptor.concept is None and concept is not None:
        descriptor.concept = concept
    return descriptor


def _descriptor_links(
    session: Session,
    rows: list[dict[str, str]],
    molecules: dict[str, Molecule],
    descriptors: dict[tuple[str, str], Descriptor],
    sources: dict[str, Source],
    stats: DatasetImportStats,
) -> None:
    links = {
        (link.molecule_id, link.descriptor_id, link.source_id)
        for link in session.scalars(select(MoleculeDescriptor))
    }
    for row in rows:
        molecule = molecules.get(row["cas"].strip())
        if molecule is None:
            continue
        descriptor = _descriptor(
            session, descriptors, row["text"], row["lang"], concept=None, stats=stats
        )
        if descriptor is None:
            continue
        session.flush()
        source = sources.get(row["source"].strip())
        key = (molecule.id, descriptor.id, source.id if source else None)
        if key in links:
            continue
        session.add(
            MoleculeDescriptor(
                molecule_id=molecule.id,
                descriptor_id=descriptor.id,
                source_id=source.id if source else None,
                rank=_int(row["rank"]),
            )
        )
        links.add(key)
        stats.descriptor_links += 1


def _evidence(
    session: Session,
    rows: list[dict[str, str]],
    molecules: dict[str, Molecule],
    sources: dict[str, Source],
    stats: DatasetImportStats,
) -> None:
    receptors = {item.symbol: item for item in session.scalars(select(Receptor))}
    seen = {
        (activity.molecule_id, activity.receptor_id, activity.assay)
        for activity in session.scalars(select(ReceptorActivity))
    }
    for row in rows:
        molecule = molecules.get(row["cas"].strip())
        symbol = row["receptor"].strip()
        if molecule is None or not symbol:
            continue
        receptor = receptors.get(symbol)
        if receptor is None:
            receptor = Receptor(
                symbol=symbol,
                family=row["family"] or None,
                species=row["organism"] or "Homo sapiens",
            )
            session.add(receptor)
            receptors[symbol] = receptor
            stats.receptors += 1
        session.flush()
        assay = row["assay"] or "cAMP"
        if (molecule.id, receptor.id, assay) in seen:
            continue
        source = sources.get(row["source"].strip())
        session.add(
            ReceptorActivity(
                molecule_id=molecule.id,
                receptor_id=receptor.id,
                assay=assay,
                ec50_um=_float(row["ec50_um"]),
                efficacy=_float(row["efficacy"]),
                source_id=source.id if source else None,
            )
        )
        seen.add((molecule.id, receptor.id, assay))
        stats.activities += 1


def _records(
    session: Session,
    rows: list[dict[str, str]],
    molecules: dict[str, Molecule],
    sources: dict[str, Source],
    stats: DatasetImportStats,
) -> None:
    existing = {
        (record.source_id, record.external_id) for record in session.scalars(select(SourceRecord))
    }
    for row in rows:
        source = sources.get(row["source"].strip())
        external_id = row["external_id"].strip()
        if source is None or not external_id:
            continue
        if (source.id, external_id) in existing:
            continue
        molecule = molecules.get(row["cas"].strip())
        # The hazard is the one payload field the package carries: it is this project's
        # own sentence (CC BY 4.0), not an upstream record, and a site rebuilt from the
        # package would otherwise lose every badge on the odourless-gas layer.
        payload: dict[str, str] = {}
        if (row.get("hazard") or "").strip():
            payload["hazard"] = row["hazard"].strip()
        if (row.get("hazard_note") or "").strip():
            payload["note"] = row["hazard_note"].strip()
        session.add(
            SourceRecord(
                source_id=source.id,
                external_id=external_id,
                raw_name=row["raw_name"] or None,
                raw_cas=row["raw_cas"] or None,
                molecule_id=molecule.id if molecule else None,
                match_method=row["match_method"] or "unmatched",
                payload=payload,
            )
        )
        existing.add((source.id, external_id))
        stats.records += 1


def _split(cell: str) -> list[str]:
    return [part.strip() for part in (cell or "").split(";") if part.strip()]
