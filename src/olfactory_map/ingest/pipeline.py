"""Ingest pipeline: parse rows -> align on CAS -> link descriptors -> fit curves."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    Descriptor,
    DescriptorConcept,
    Molecule,
    MoleculeDescriptor,
    Receptor,
    ReceptorActivity,
    Sensor,
    SensorResponseCurve,
    SensorResponsePoint,
    Source,
    SourceRecord,
)
from ..services.cas import extract_cas, is_provisional
from ..services.curve import fit_power_law
from ..services.descriptors import detect_lang, normalize_term
from ..services.merge import resolve_cas
from ..services.vocabulary import build_term_index
from .adapters import ADAPTERS, RawRecord, RawSensorPoint
from .olfactionbase_pairs import RawReceptorPair
from .resolutions import NameResolver

logger = logging.getLogger(__name__)

FAMILY_RE = re.compile(r"^[A-Za-z]+")


def _receptor_family(symbol: str) -> str | None:
    """``OR52D1`` -> ``OR``, ``MOR261-1`` -> ``MOR``."""
    match = FAMILY_RE.match(symbol)
    return match.group(0).upper() if match else None


@dataclass(slots=True)
class IngestStats:
    """What one ingest run changed."""

    source: str = ""
    seen: int = 0
    created: int = 0
    updated: int = 0
    skipped: int = 0
    unmatched: int = 0
    molecules_created: int = 0
    molecules_matched: int = 0
    descriptors_linked: int = 0
    names_resolved: int = 0
    sensor_points: int = 0
    curves_fitted: int = 0
    receptors_created: int = 0
    receptor_activities: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "seen": self.seen,
            "created": self.created,
            "updated": self.updated,
            "skipped": self.skipped,
            "unmatched": self.unmatched,
            "molecules_created": self.molecules_created,
            "molecules_matched": self.molecules_matched,
            "descriptors_linked": self.descriptors_linked,
            "names_resolved": self.names_resolved,
            "sensor_points": self.sensor_points,
            "curves_fitted": self.curves_fitted,
            "receptors_created": self.receptors_created,
            "receptor_activities": self.receptor_activities,
        }


class Ingestor:
    """Idempotent writer for upstream exports and lab measurements."""

    def __init__(
        self,
        session: Session,
        *,
        term_index: Mapping[tuple[str, str], str] | None = None,
        resolve_names: bool = True,
    ) -> None:
        self.session = session
        self.term_index = dict(term_index) if term_index is not None else build_term_index()
        self.resolver = NameResolver.from_session(session) if resolve_names else None
        self._sources: dict[str, Source] = {}

    def ensure_source(
        self,
        slug: str,
        *,
        name: str | None = None,
        url: str | None = None,
        license_note: str | None = None,
    ) -> Source:
        cached = self._sources.get(slug)
        if cached is not None:
            return cached
        source = self.session.scalar(select(Source).where(Source.slug == slug))
        if source is None:
            adapter = ADAPTERS.get(slug)
            source = Source(
                slug=slug,
                name=name or (adapter.name if adapter else slug),
                url=url or (adapter.url if adapter else None),
                license_note=license_note or (adapter.license_note if adapter else None),
            )
            self.session.add(source)
            self.session.flush()
        self._sources[slug] = source
        return source

    def ingest(self, records: Iterable[RawRecord], *, force: bool = False) -> IngestStats:
        """Upsert odor records; returns counters for the caller to report."""
        stats = IngestStats()
        for record in records:
            stats.source = record.source_slug
            stats.seen += 1
            source = self.ensure_source(record.source_slug)

            existing = self.session.scalar(
                select(SourceRecord).where(
                    SourceRecord.source_id == source.id,
                    SourceRecord.external_id == record.external_id,
                )
            )
            if existing is not None and not force:
                stats.skipped += 1
                continue

            molecule, method = self._resolve_molecule(
                record.cas or record.name, record.name, stats, record.source_slug
            )

            if existing is None:
                self.session.add(
                    SourceRecord(
                        source_id=source.id,
                        external_id=record.external_id,
                        raw_name=record.name,
                        raw_cas=record.cas,
                        molecule_id=molecule.id if molecule else None,
                        match_method=method,
                        payload=dict(record.payload),
                    )
                )
                stats.created += 1
            else:
                # If the stored name still came from this very record, let the new
                # record correct it (e.g. a name that upstream fixed or we re-parsed).
                if molecule is not None and existing.raw_name and record.name:
                    self._rename_if_named(
                        molecule,
                        existing.raw_name,
                        record.name,
                        record.source_slug,
                        molecule.cas,
                    )
                existing.raw_name = record.name
                existing.raw_cas = record.cas
                existing.molecule_id = molecule.id if molecule else None
                existing.match_method = method
                existing.payload = dict(record.payload)
                stats.updated += 1

            if molecule is None:
                stats.unmatched += 1
                logger.warning(
                    "no molecule match for %s record %s", record.source_slug, record.name
                )
                continue

            self._link_descriptors(molecule, record.descriptors, source, stats)

        self.session.flush()
        return stats

    def ingest_sensor_points(self, points: Iterable[RawSensorPoint]) -> IngestStats:
        """Store measurements, then refit the curves they affect."""
        stats = IngestStats()
        touched: set[tuple[int, int]] = set()
        for point in points:
            stats.source = point.source_slug
            stats.seen += 1
            source = self.ensure_source(point.source_slug, name="实验室传感器响应 CSV")
            molecule, _method = self._resolve_molecule(
                point.cas or point.name, point.name, stats, point.source_slug
            )

            if molecule is None:
                stats.unmatched += 1
                continue

            sensor = self.session.scalar(
                select(Sensor).where(Sensor.device == point.device, Sensor.channel == point.channel)
            )
            if sensor is None:
                sensor = Sensor(
                    device=point.device, channel=point.channel, sensor_type=point.sensor_type
                )
                self.session.add(sensor)
                self.session.flush()

            existing = self.session.scalar(
                select(SensorResponsePoint).where(
                    SensorResponsePoint.sensor_id == sensor.id,
                    SensorResponsePoint.molecule_id == molecule.id,
                    SensorResponsePoint.concentration_ppm == point.concentration_ppm,
                )
            )
            if existing is None:
                self.session.add(
                    SensorResponsePoint(
                        sensor_id=sensor.id,
                        molecule_id=molecule.id,
                        concentration_ppm=point.concentration_ppm,
                        response=point.response,
                        temperature_c=point.temperature_c,
                        humidity_pct=point.humidity_pct,
                        source_id=source.id,
                    )
                )
                stats.sensor_points += 1
            else:
                existing.response = point.response
                existing.temperature_c = point.temperature_c
                existing.humidity_pct = point.humidity_pct
                existing.source_id = source.id
                stats.updated += 1

            touched.add((sensor.id, molecule.id))

        self.session.flush()
        stats.curves_fitted = self.refit_curves(touched)
        return stats

    def refit_curves(self, pairs: Iterable[tuple[int, int]] | None = None) -> int:
        """(Re)fit power-law curves for the given ``(sensor_id, molecule_id)`` pairs."""
        targets = list(pairs) if pairs is not None else self._sensor_molecule_pairs()
        fitted = 0
        for sensor_id, molecule_id in targets:
            points = list(
                self.session.scalars(
                    select(SensorResponsePoint).where(
                        SensorResponsePoint.sensor_id == sensor_id,
                        SensorResponsePoint.molecule_id == molecule_id,
                    )
                )
            )
            try:
                fit = fit_power_law([(p.concentration_ppm, p.response) for p in points])
            except ValueError:
                continue

            curve = self.session.scalar(
                select(SensorResponseCurve).where(
                    SensorResponseCurve.sensor_id == sensor_id,
                    SensorResponseCurve.molecule_id == molecule_id,
                    SensorResponseCurve.model == "power_law",
                )
            )
            params = {
                "a": fit.a,
                "b": fit.b,
                "formula": "response = a * concentration_ppm ** b",
            }
            if curve is None:
                self.session.add(
                    SensorResponseCurve(
                        sensor_id=sensor_id,
                        molecule_id=molecule_id,
                        model="power_law",
                        params=params,
                        r2=fit.r2,
                        n_points=fit.n_points,
                    )
                )
            else:
                curve.params = params
                curve.r2 = fit.r2
                curve.n_points = fit.n_points
            fitted += 1
        self.session.flush()
        return fitted

    def ingest_receptor_pairs(self, pairs: Iterable[RawReceptorPair]) -> IngestStats:
        """Store receptor–odorant evidence; potency stays NULL when the source has none."""
        stats = IngestStats()
        receptor_cache: dict[str, Receptor] = {}
        for pair in pairs:
            stats.source = "olfactionbase"
            stats.seen += 1
            source = self.ensure_source("olfactionbase")
            molecule, _method = self._resolve_molecule(pair.cas, None, stats, source.slug)
            if molecule is None:
                stats.unmatched += 1
                continue

            receptor = receptor_cache.get(pair.receptor)
            if receptor is None:
                receptor = self.session.scalar(
                    select(Receptor).where(Receptor.symbol == pair.receptor)
                )
                if receptor is None:
                    receptor = Receptor(
                        symbol=pair.receptor,
                        family=_receptor_family(pair.receptor),
                        species=pair.organism or "Homo sapiens",
                    )
                    self.session.add(receptor)
                    self.session.flush()
                    stats.receptors_created += 1
                receptor_cache[pair.receptor] = receptor

            assay = "OR-odorant pair"
            existing = self.session.scalar(
                select(ReceptorActivity).where(
                    ReceptorActivity.molecule_id == molecule.id,
                    ReceptorActivity.receptor_id == receptor.id,
                    ReceptorActivity.assay == assay,
                )
            )
            if existing is None:
                self.session.add(
                    ReceptorActivity(
                        molecule_id=molecule.id,
                        receptor_id=receptor.id,
                        assay=assay,
                        source_id=source.id,
                    )
                )
                stats.receptor_activities += 1
            else:
                stats.skipped += 1

        self.session.flush()
        return stats

    def _sensor_molecule_pairs(self) -> list[tuple[int, int]]:
        rows = self.session.execute(
            select(SensorResponsePoint.sensor_id, SensorResponsePoint.molecule_id).distinct()
        ).all()
        return [(int(sensor_id), int(molecule_id)) for sensor_id, molecule_id in rows]

    def _resolve_molecule(
        self,
        cas_raw: str | None,
        name: str | None,
        stats: IngestStats,
        source_slug: str | None = None,
    ) -> tuple[Molecule | None, str]:
        """Align a source row onto a molecule. Returns ``(molecule, match_method)``.

        Precedence: a valid CAS number, then a human-adjudicated name resolution
        (only when that name is unambiguous for the source), then an exact name
        match. A CAS always either finds the existing molecule or creates a stub
        that later sources and the Chinese supplement can enrich.
        """
        method = "cas"
        raw_key = (cas_raw or "").strip()
        # A provisional key means "the source knows the compound, not the registry
        # number"; anything else goes through normal CAS extraction.
        cas: str | None = raw_key.lower() if is_provisional(raw_key) else extract_cas(cas_raw)
        if cas is None and self.resolver is not None:
            resolved = self.resolver.cas_for(name or "", source_slug)
            if resolved is not None:
                cas, method = resolved, "resolution"
                stats.names_resolved += 1

        if cas:
            molecule = resolve_cas(self.session, cas)
            if molecule is not None:
                stats.molecules_matched += 1
                self._apply_preferred_name(molecule, name, source_slug, cas)
                match = method if molecule.cas == cas else "cas_alias"
                return molecule, match
            preferred = self._resolved_preferred_name(name, source_slug, cas)
            molecule = Molecule(cas=cas, preferred_name=preferred or (name or "").strip() or cas)
            self.session.add(molecule)
            self.session.flush()
            stats.molecules_created += 1
            return molecule, method

        cleaned = (name or "").strip()
        if cleaned:
            molecule = self.session.scalar(
                select(Molecule).where(func.lower(Molecule.preferred_name) == cleaned.lower())
            )
            if molecule is not None:
                stats.molecules_matched += 1
                return molecule, "name"
        return None, "unmatched"

    def _resolved_preferred_name(
        self, name: str | None, source_slug: str | None, cas: str
    ) -> str | None:
        if self.resolver is None or not name:
            return None
        return self.resolver.preferred_name_for(name, source_slug, cas)

    def _rename_if_named(
        self,
        molecule: Molecule,
        expected_name: str | None,
        new_name: str | None,
        source_slug: str | None,
        cas: str,
    ) -> None:
        """Rename a molecule that still carries ``expected_name``.

        Used for two things: replacing an ambiguous name with its adjudicated one,
        and repairing a name when its own source record changes on re-ingest. A name
        curated elsewhere is never touched.
        """
        if not expected_name or not new_name:
            return
        if normalize_term(molecule.preferred_name) != normalize_term(expected_name):
            return
        preferred = self._resolved_preferred_name(new_name, source_slug, cas)
        molecule.preferred_name = preferred or new_name.strip()

    def _apply_preferred_name(
        self, molecule: Molecule, name: str | None, source_slug: str | None, cas: str
    ) -> None:
        """Replace an ambiguous raw name with its adjudicated preferred name."""
        if not name or self._resolved_preferred_name(name, source_slug, cas) is None:
            return
        self._rename_if_named(molecule, name, name, source_slug, cas)

    def _link_descriptors(
        self,
        molecule: Molecule,
        terms: Iterable[str],
        source: Source,
        stats: IngestStats,
    ) -> None:
        for rank, term in enumerate(terms):
            normalized = normalize_term(term)
            if not normalized:
                continue
            lang = detect_lang(term)
            descriptor = self.session.scalar(
                select(Descriptor).where(
                    Descriptor.lang == lang, Descriptor.normalized == normalized
                )
            )
            if descriptor is None:
                concept_slug = self.term_index.get((lang, normalized))
                concept_id = None
                if concept_slug:
                    concept = self.session.scalar(
                        select(DescriptorConcept).where(DescriptorConcept.slug == concept_slug)
                    )
                    concept_id = concept.id if concept else None
                descriptor = Descriptor(
                    lang=lang,
                    text=term.strip(),
                    normalized=normalized,
                    concept_id=concept_id,
                )
                self.session.add(descriptor)
                self.session.flush()

            link = self.session.scalar(
                select(MoleculeDescriptor).where(
                    MoleculeDescriptor.molecule_id == molecule.id,
                    MoleculeDescriptor.descriptor_id == descriptor.id,
                    MoleculeDescriptor.source_id == source.id,
                )
            )
            if link is None:
                self.session.add(
                    MoleculeDescriptor(
                        molecule_id=molecule.id,
                        descriptor_id=descriptor.id,
                        source_id=source.id,
                        rank=rank,
                    )
                )
                stats.descriptors_linked += 1
