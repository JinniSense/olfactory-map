"""What each receptor's ligands smell of.

A receptor has no odour of its own. All we can say about OR1G1 is what the molecules
that activate it smell like, and that is only meaningful against the catalogue's
background: "fruity" is the most common word in the index, so every receptor would look
fruity if the counts were shown raw. Each reading therefore carries a *lift* -- the
share of the receptor's ligands that smell of a concept, divided by that concept's share
of the whole index.

Two honest limits, both stated on the page:

* the ligand set is what some laboratory chose to test, not the receptive field. A
  receptor tested with 12 esters says more about the assay than about the receptor;
* the odour belongs to the ligand, taken from its descriptor sources -- nobody here has
  measured what the receptor "detects".
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session

from ..models import Descriptor, DescriptorConcept, MoleculeDescriptor, Receptor, ReceptorActivity

# Below this many ligands with odour words a spectrum is noise; above it the top
# concepts are worth a look. Three is a judgement call, not a measurement.
MINIMUM_LIGANDS = 3
# A concept carried by a single ligand is a coincidence, not a reading: plotted by lift
# it would sit at the top of every receptor (one ligand out of fifty is easy to beat).
MINIMUM_READING = 2
READINGS = 6


@dataclass(frozen=True, slots=True)
class Reading:
    """One concept in a receptor's spectrum."""

    concept: str
    category: str | None
    ligands: int
    share: float
    lift: float


@dataclass(frozen=True, slots=True)
class Spectrum:
    """A receptor, with the odours of the molecules known to activate it."""

    symbol: str
    family: str | None
    species: str
    ligands: int
    described: int
    readings: tuple[Reading, ...]


def build_spectra(
    counts: Iterable[tuple[int, str, str | None, int]],
    *,
    ligands: Mapping[int, int],
    described: Mapping[int, int],
    meta: Mapping[int, tuple[str, str | None, str]],
    background: Mapping[str, int],
    total: int,
    minimum: int = MINIMUM_LIGANDS,
    minimum_reading: int = MINIMUM_READING,
    limit: int = READINGS,
) -> list[Spectrum]:
    """Turn concept counts into per-receptor spectra, richest evidence first.

    ``counts`` is one row per (receptor, concept, category, molecules carrying it);
    ``background`` counts the same concepts across the whole index and ``total`` is how
    many molecules carry any concept at all, so the two sides of the lift are measured
    on the same footing. A receptor whose concepts all appear on a single ligand gets
    no spectrum at all rather than a column of one-off lifts.
    """
    grouped: dict[int, list[tuple[str, str | None, int]]] = defaultdict(list)
    for receptor_id, concept, category, molecules in counts:
        grouped[int(receptor_id)].append((concept, category, int(molecules)))

    spectra: list[Spectrum] = []
    for receptor_id, rows in grouped.items():
        seen = int(described.get(receptor_id, 0))
        if seen < minimum:
            continue
        symbol, family, species = meta.get(receptor_id, ("", None, ""))
        readings: list[Reading] = []
        for concept, category, molecules in rows:
            if molecules < minimum_reading:
                continue
            share = molecules / seen
            backdrop = background.get(concept, 0) / total if total else 0.0
            readings.append(
                Reading(
                    concept=concept,
                    category=category,
                    ligands=molecules,
                    share=share,
                    lift=share / backdrop if backdrop else 0.0,
                )
            )
        if not readings:
            continue
        readings.sort(key=lambda item: (-item.lift, -item.ligands, item.concept))
        spectra.append(
            Spectrum(
                symbol=symbol,
                family=family,
                species=species,
                ligands=int(ligands.get(receptor_id, 0)),
                described=seen,
                readings=tuple(readings[:limit]),
            )
        )
    spectra.sort(key=lambda item: (-item.ligands, item.symbol))
    return spectra


def load(
    session: Session, *, minimum: int = MINIMUM_LIGANDS, limit: int = READINGS
) -> list[Spectrum]:
    """The whole page in three queries: activities, concept links, background."""
    meta = {
        receptor.id: (receptor.symbol, receptor.family, receptor.species)
        for receptor in session.scalars(select(Receptor))
    }
    ligands = dict(
        session.execute(
            select(
                ReceptorActivity.receptor_id,
                func.count(distinct(ReceptorActivity.molecule_id)),
            ).group_by(ReceptorActivity.receptor_id)
        ).all()
    )
    described = dict(
        session.execute(
            select(
                ReceptorActivity.receptor_id,
                func.count(distinct(MoleculeDescriptor.molecule_id)),
            )
            .join(
                MoleculeDescriptor,
                MoleculeDescriptor.molecule_id == ReceptorActivity.molecule_id,
            )
            .group_by(ReceptorActivity.receptor_id)
        ).all()
    )
    counts = session.execute(
        select(
            ReceptorActivity.receptor_id,
            DescriptorConcept.slug,
            DescriptorConcept.category,
            func.count(distinct(MoleculeDescriptor.molecule_id)),
        )
        .join(
            MoleculeDescriptor,
            MoleculeDescriptor.molecule_id == ReceptorActivity.molecule_id,
        )
        .join(Descriptor, Descriptor.id == MoleculeDescriptor.descriptor_id)
        .join(DescriptorConcept, DescriptorConcept.id == Descriptor.concept_id)
        .group_by(ReceptorActivity.receptor_id, DescriptorConcept.id)
    ).all()
    background = dict(
        session.execute(
            select(
                DescriptorConcept.slug,
                func.count(distinct(MoleculeDescriptor.molecule_id)),
            )
            .join(Descriptor, Descriptor.concept_id == DescriptorConcept.id)
            .join(MoleculeDescriptor, MoleculeDescriptor.descriptor_id == Descriptor.id)
            .group_by(DescriptorConcept.slug)
        ).all()
    )
    total = session.scalar(select(func.count(distinct(MoleculeDescriptor.molecule_id)))) or 0
    return build_spectra(
        [(row[0], row[1], row[2], row[3]) for row in counts],
        ligands=ligands,
        described=described,
        meta=meta,
        background=background,
        total=int(total),
        minimum=minimum,
        limit=limit,
    )
