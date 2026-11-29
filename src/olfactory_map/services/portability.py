"""Whole-index export and import.

Re-scraping the upstreams takes half an hour (35 Flavornet pages plus ~860 PubChem
lookups), so the index is worth moving between databases directly. A dump is a
single JSON document keyed by CAS, which also makes it reviewable and diffable.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import (
    Descriptor,
    DescriptorConcept,
    Molecule,
    MoleculeCas,
    MoleculeDescriptor,
    MoleculeName,
    NameResolution,
    Receptor,
    ReceptorActivity,
    Sensor,
    SensorResponseCurve,
    SensorResponsePoint,
    Source,
    SourceRecord,
)
from .descriptors import normalize_term

FORMAT_NAME = "olfactory-map"
FORMAT_VERSION = 1


@dataclass(slots=True)
class ImportStats:
    """Rows created by :func:`import_index`; ``skipped`` counts pre-existing rows."""

    sources: int = 0
    concepts: int = 0
    descriptors: int = 0
    resolutions: int = 0
    molecules: int = 0
    cas_aliases: int = 0
    source_records: int = 0
    descriptor_links: int = 0
    receptors: int = 0
    receptor_activities: int = 0
    names: int = 0
    sensors: int = 0
    sensor_points: int = 0
    sensor_curves: int = 0
    skipped: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "sources": self.sources,
            "concepts": self.concepts,
            "descriptors": self.descriptors,
            "resolutions": self.resolutions,
            "molecules": self.molecules,
            "cas_aliases": self.cas_aliases,
            "names": self.names,
            "source_records": self.source_records,
            "descriptor_links": self.descriptor_links,
            "receptors": self.receptors,
            "receptor_activities": self.receptor_activities,
            "sensors": self.sensors,
            "sensor_points": self.sensor_points,
            "sensor_curves": self.sensor_curves,
            "skipped": self.skipped,
        }


# --------------------------------------------------------------------------- #
# export
# --------------------------------------------------------------------------- #


def export_index(session: Session) -> dict[str, Any]:
    """Serialize the whole index into one JSON-ready document."""
    molecules = session.scalars(
        select(Molecule)
        .options(
            selectinload(Molecule.cas_aliases),
            selectinload(Molecule.names),
            selectinload(Molecule.descriptor_links).selectinload(MoleculeDescriptor.descriptor),
            selectinload(Molecule.source_records).selectinload(SourceRecord.source),
            selectinload(Molecule.receptor_activities).selectinload(ReceptorActivity.receptor),
            selectinload(Molecule.receptor_activities).selectinload(ReceptorActivity.source),
            selectinload(Molecule.sensor_points).selectinload(SensorResponsePoint.sensor),
            selectinload(Molecule.sensor_curves).selectinload(SensorResponseCurve.sensor),
        )
        .order_by(Molecule.cas)
    ).all()

    return {
        "format": FORMAT_NAME,
        "version": FORMAT_VERSION,
        "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "sources": [
            {
                "slug": source.slug,
                "name": source.name,
                "url": source.url,
                "license_note": source.license_note,
            }
            for source in session.scalars(select(Source).order_by(Source.slug))
        ],
        "concepts": [
            {
                "slug": concept.slug,
                "category": concept.category,
                "descriptors": [
                    {"lang": item.lang, "text": item.text, "normalized": item.normalized}
                    for item in sorted(concept.descriptors, key=lambda d: (d.lang, d.normalized))
                ],
            }
            for concept in session.scalars(
                select(DescriptorConcept)
                .options(selectinload(DescriptorConcept.descriptors))
                .order_by(DescriptorConcept.slug)
            )
        ],
        "resolutions": [
            {
                "raw_name": row.raw_name,
                "source": row.source.slug if row.source else None,
                "cas": row.cas,
                "preferred_name": row.preferred_name,
            }
            for row in session.scalars(
                select(NameResolution)
                .options(selectinload(NameResolution.source))
                .order_by(NameResolution.raw_name_key, NameResolution.cas)
            )
        ],
        "molecules": [_export_molecule(molecule) for molecule in molecules],
        # Records that never aligned to a molecule are evidence too: the audit
        # reports them, and losing them would make a re-import look cleaner than
        # the index actually is.
        "unmatched_records": [
            {
                "source": record.source.slug if record.source else None,
                "external_id": record.external_id,
                "raw_name": record.raw_name,
                "raw_cas": record.raw_cas,
                "match_method": record.match_method,
                "payload": record.payload,
            }
            for record in session.scalars(
                select(SourceRecord)
                .options(selectinload(SourceRecord.source))
                .where(SourceRecord.molecule_id.is_(None))
                .order_by(SourceRecord.source_id, SourceRecord.external_id)
            )
        ],
    }


def _export_molecule(molecule: Molecule) -> dict[str, Any]:
    return {
        "cas": molecule.cas,
        "preferred_name": molecule.preferred_name,
        "iupac_name": molecule.iupac_name,
        "formula": molecule.formula,
        "molecular_weight": molecule.molecular_weight,
        "smiles": molecule.smiles,
        "inchi_key": molecule.inchi_key,
        "cas_aliases": sorted(alias.cas for alias in molecule.cas_aliases),
        "names": [
            {
                "lang": name.lang,
                "text": name.text,
                "source": name.source,
                "note": name.note,
                "preferred": name.is_preferred,
            }
            for name in sorted(molecule.names, key=lambda item: (item.lang, not item.is_preferred))
        ],
        "descriptors": [
            {
                "lang": link.descriptor.lang,
                "text": link.descriptor.text,
                "source": link.source.slug if link.source else None,
                "rank": link.rank,
            }
            for link in molecule.descriptor_links
        ],
        "source_records": [
            {
                "source": record.source.slug if record.source else None,
                "external_id": record.external_id,
                "raw_name": record.raw_name,
                "raw_cas": record.raw_cas,
                "match_method": record.match_method,
                "payload": record.payload,
            }
            for record in molecule.source_records
        ],
        "receptor_activities": [
            {
                "receptor": activity.receptor.symbol,
                "organism": activity.receptor.species,
                "family": activity.receptor.family,
                "assay": activity.assay,
                "ec50_um": activity.ec50_um,
                "efficacy": activity.efficacy,
                "source": activity.source.slug if activity.source else None,
            }
            for activity in molecule.receptor_activities
        ],
        "sensor_points": [
            {
                "device": point.sensor.device,
                "channel": point.sensor.channel,
                "sensor_type": point.sensor.sensor_type,
                "concentration_ppm": point.concentration_ppm,
                "response": point.response,
                "temperature_c": point.temperature_c,
                "humidity_pct": point.humidity_pct,
            }
            for point in molecule.sensor_points
        ],
        "sensor_curves": [
            {
                "device": curve.sensor.device,
                "channel": curve.sensor.channel,
                "sensor_type": curve.sensor.sensor_type,
                "model": curve.model,
                "params": curve.params,
                "r2": curve.r2,
                "n_points": curve.n_points,
            }
            for curve in molecule.sensor_curves
        ],
    }


def write_export(session: Session, path: Path) -> int:
    """Write the dump to ``path``; returns the molecule count."""
    payload = export_index(session)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return len(payload["molecules"])


def load_export(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("format") != FORMAT_NAME:
        raise ValueError(f"{path} is not an olfactory-map export")
    version = payload.get("version")
    if version != FORMAT_VERSION:
        raise ValueError(f"unsupported export version {version!r} (expected {FORMAT_VERSION})")
    return payload


# --------------------------------------------------------------------------- #
# import
# --------------------------------------------------------------------------- #


def import_index(session: Session, payload: dict[str, Any]) -> ImportStats:
    """Load a dump into a database, skipping rows that already exist."""
    stats = ImportStats()

    sources: dict[str, Source] = {}
    for row in payload.get("sources", []):
        source, created = _upsert(
            session,
            Source,
            key={"slug": row["slug"]},
            values={
                "name": row.get("name") or row["slug"],
                "url": row.get("url"),
                "license_note": row.get("license_note"),
            },
        )
        sources[source.slug] = source
        _count(stats, "sources", created)

    concepts: dict[str, DescriptorConcept] = {}
    descriptors: dict[tuple[str, str], Descriptor] = {}
    for row in payload.get("concepts", []):
        concept, created = _upsert(
            session,
            DescriptorConcept,
            key={"slug": row["slug"]},
            values={"category": row.get("category")},
        )
        concepts[concept.slug] = concept
        _count(stats, "concepts", created)
        for item in row.get("descriptors", []):
            descriptor, created = _upsert(
                session,
                Descriptor,
                key={"lang": item["lang"], "normalized": item["normalized"]},
                values={"text": item["text"], "concept_id": concept.id},
            )
            descriptors[(descriptor.lang, descriptor.normalized)] = descriptor
            _count(stats, "descriptors", created)

    for row in payload.get("resolutions", []):
        source = sources.get(row["source"]) if row.get("source") else None
        _, created = _upsert(
            session,
            NameResolution,
            key={
                "raw_name_key": normalize_term(row["raw_name"]),
                "source_id": source.id if source else None,
                "cas": row["cas"],
            },
            values={"raw_name": row["raw_name"], "preferred_name": row["preferred_name"]},
        )
        _count(stats, "resolutions", created)

    receptors: dict[str, Receptor] = {}
    sensors: dict[tuple[str, str], Sensor] = {}

    for item in payload.get("unmatched_records", []):
        source = sources.get(item.get("source"))
        if source is None:
            stats.skipped += 1
            continue
        _, created = _upsert(
            session,
            SourceRecord,
            key={"source_id": source.id, "external_id": item["external_id"]},
            values={
                "raw_name": item.get("raw_name"),
                "raw_cas": item.get("raw_cas"),
                "molecule_id": None,
                "match_method": item.get("match_method") or "unmatched",
                "payload": item.get("payload") or {},
            },
        )
        _count(stats, "source_records", created)

    for row in payload.get("molecules", []):
        molecule, created = _upsert(
            session,
            Molecule,
            key={"cas": row["cas"]},
            values={"preferred_name": row["preferred_name"]},
        )
        _count(stats, "molecules", created)
        for attribute in ("iupac_name", "formula", "molecular_weight", "smiles", "inchi_key"):
            value = row.get(attribute)
            if value is not None:
                setattr(molecule, attribute, value)

        for alias_cas in row.get("cas_aliases", []):
            _, created = _upsert(
                session,
                MoleculeCas,
                key={"cas": alias_cas},
                values={"molecule_id": molecule.id, "note": "imported alias"},
            )
            _count(stats, "cas_aliases", created)

        for item in row.get("names", []):
            _, created = _upsert(
                session,
                MoleculeName,
                key={"molecule_id": molecule.id, "lang": item["lang"], "text": item["text"]},
                values={
                    "source": item.get("source") or "imported",
                    "note": item.get("note"),
                    "is_preferred": bool(item.get("preferred")),
                },
            )
            _count(stats, "names", created)

        for item in row.get("source_records", []):
            source = sources.get(item.get("source"))
            if source is None:
                stats.skipped += 1
                continue
            _, created = _upsert(
                session,
                SourceRecord,
                key={"source_id": source.id, "external_id": item["external_id"]},
                values={
                    "raw_name": item.get("raw_name"),
                    "raw_cas": item.get("raw_cas"),
                    "molecule_id": molecule.id,
                    "match_method": item.get("match_method") or "cas",
                    "payload": item.get("payload") or {},
                },
            )
            _count(stats, "source_records", created)

        for item in row.get("descriptors", []):
            descriptor = descriptors.get((item["lang"], normalize_term(item["text"])))
            if descriptor is None:
                descriptor, created = _upsert(
                    session,
                    Descriptor,
                    key={"lang": item["lang"], "normalized": normalize_term(item["text"])},
                    values={"text": item["text"]},
                )
                descriptors[(descriptor.lang, descriptor.normalized)] = descriptor
                _count(stats, "descriptors", created)
            source = sources.get(item.get("source")) if item.get("source") else None
            _, created = _upsert(
                session,
                MoleculeDescriptor,
                key={
                    "molecule_id": molecule.id,
                    "descriptor_id": descriptor.id,
                    "source_id": source.id if source else None,
                },
                values={"rank": item.get("rank")},
            )
            _count(stats, "descriptor_links", created)

        for item in row.get("receptor_activities", []):
            receptor = receptors.get(item["receptor"])
            if receptor is None:
                receptor, created = _upsert(
                    session,
                    Receptor,
                    key={"symbol": item["receptor"]},
                    values={
                        "family": item.get("family"),
                        "species": item.get("organism") or "Homo sapiens",
                    },
                )
                receptors[receptor.symbol] = receptor
                _count(stats, "receptors", created)
            source = sources.get(item.get("source")) if item.get("source") else None
            _, created = _upsert(
                session,
                ReceptorActivity,
                key={
                    "molecule_id": molecule.id,
                    "receptor_id": receptor.id,
                    "assay": item.get("assay") or "OR-odorant pair",
                },
                values={
                    "ec50_um": item.get("ec50_um"),
                    "efficacy": item.get("efficacy"),
                    "source_id": source.id if source else None,
                },
            )
            _count(stats, "receptor_activities", created)

        for item in row.get("sensor_points", []):
            sensor = _sensor(session, sensors, item, stats)
            _, created = _upsert(
                session,
                SensorResponsePoint,
                key={
                    "sensor_id": sensor.id,
                    "molecule_id": molecule.id,
                    "concentration_ppm": item["concentration_ppm"],
                },
                values={
                    "response": item["response"],
                    "temperature_c": item.get("temperature_c"),
                    "humidity_pct": item.get("humidity_pct"),
                },
            )
            _count(stats, "sensor_points", created)

        for item in row.get("sensor_curves", []):
            sensor = _sensor(session, sensors, item, stats)
            _, created = _upsert(
                session,
                SensorResponseCurve,
                key={
                    "sensor_id": sensor.id,
                    "molecule_id": molecule.id,
                    "model": item.get("model") or "power_law",
                },
                values={
                    "params": item.get("params") or {},
                    "r2": item.get("r2") or 0.0,
                    "n_points": item.get("n_points") or 0,
                },
            )
            _count(stats, "sensor_curves", created)

    session.flush()
    return stats


def _count(stats: ImportStats, field_name: str, created: bool) -> None:
    if created:
        setattr(stats, field_name, getattr(stats, field_name) + 1)
    else:
        stats.skipped += 1


def _sensor(
    session: Session,
    cache: dict[tuple[str, str], Sensor],
    item: dict[str, Any],
    stats: ImportStats,
) -> Sensor:
    key = (item["device"], item["channel"])
    sensor = cache.get(key)
    if sensor is None:
        sensor, created = _upsert(
            session,
            Sensor,
            key={"device": item["device"], "channel": item["channel"]},
            values={"sensor_type": item.get("sensor_type") or "MOS"},
        )
        cache[key] = sensor
        _count(stats, "sensors", created)
    return sensor


def _upsert(
    session: Session, model: type, *, key: dict[str, Any], values: dict[str, Any]
) -> tuple[Any, bool]:
    """Fetch by ``key``; insert with ``key + values`` when missing.

    Returns ``(row, created)``.
    """
    row = session.scalar(select(model).filter_by(**key))
    if row is not None:
        return row, False
    row = model(**key, **values)
    session.add(row)
    session.flush()
    return row, True


__all__ = [
    "FORMAT_NAME",
    "FORMAT_VERSION",
    "ImportStats",
    "export_index",
    "import_index",
    "load_export",
    "write_export",
]
