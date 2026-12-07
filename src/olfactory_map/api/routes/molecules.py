"""Molecule endpoints: the four-way index (molecule, receptor, sensor, description)."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request, Response
from sqlalchemy import select

from ...models import Molecule, MoleculeDescriptor
from ...services import detection as detection_service
from ...services import odour_similarity, similarity
from ...services.cas import extract_cas
from ...services.experimental import mol_block as experimental_mol_block
from ...services.hazard import recorded_hazard
from ...services.search import MoleculeFilter, find_molecule_by_cas, search_molecules
from ...services.structures import conformer_mol_block, render_3d_svg, render_png, render_svg
from ..deps import SessionDep
from ..schemas import (
    HazardOut,
    MoleculeDescriptorOut,
    MoleculeDetailOut,
    MoleculePageOut,
    MoleculeSummaryOut,
    OdourNeighbourOut,
    ReceptorActivityOut,
    SensorCurveOut,
    SourceRefOut,
)
from .detection import method_out

router = APIRouter(prefix="/molecules", tags=["molecules"])

MAX_DESCRIPTORS_PER_LANG = 8


def _descriptor_texts(molecule: Molecule, lang: str) -> list[str]:
    texts = [
        link.descriptor.text
        for link in molecule.descriptor_links
        if link.descriptor is not None and link.descriptor.lang == lang
    ]
    return list(dict.fromkeys(texts))


def _source_slugs(molecule: Molecule) -> list[str]:
    return sorted({record.source.slug for record in molecule.source_records if record.source})


def _summary(molecule: Molecule) -> MoleculeSummaryOut:
    return MoleculeSummaryOut(
        cas=molecule.cas,
        preferred_name=molecule.preferred_name,
        formula=molecule.formula,
        descriptors_zh=_descriptor_texts(molecule, "zh")[:MAX_DESCRIPTORS_PER_LANG],
        descriptors_en=_descriptor_texts(molecule, "en")[:MAX_DESCRIPTORS_PER_LANG],
        sources=_source_slugs(molecule),
    )


def _molecule_descriptors(molecule: Molecule) -> list[MoleculeDescriptorOut]:
    """One row per descriptor, carrying every source that asserted it."""
    order: list[int] = []
    by_id: dict[int, MoleculeDescriptor] = {}
    sources: dict[int, set[str]] = defaultdict(set)
    for link in molecule.descriptor_links:
        descriptor = link.descriptor
        if descriptor.id not in by_id:
            by_id[descriptor.id] = link
            order.append(descriptor.id)
        if link.source is not None:
            sources[descriptor.id].add(link.source.slug)

    result: list[MoleculeDescriptorOut] = []
    for descriptor_id in order:
        link = by_id[descriptor_id]
        descriptor = link.descriptor
        concept = descriptor.concept
        result.append(
            MoleculeDescriptorOut(
                id=descriptor.id,
                lang=descriptor.lang,
                text=descriptor.text,
                normalized=descriptor.normalized,
                concept_slug=concept.slug if concept else None,
                category=concept.category if concept else None,
                sources=sorted(sources[descriptor_id]),
            )
        )
    return result


def _zh_name(molecule: Molecule) -> str | None:
    """The preferred Chinese name; aliases stay out of the main display."""
    names = [name for name in molecule.names if name.lang == "zh"]
    if not names:
        return None
    return next((name.text for name in names if name.is_preferred), names[0].text)


def _en_name(molecule: Molecule) -> str | None:
    """The English name we added where upstream had none (see ``enrich --names``)."""
    return next(
        (name.text for name in molecule.names if name.lang == "en" and name.is_preferred),
        None,
    )


def _hazard_out(molecule: Molecule) -> HazardOut | None:
    """The recorded hazard, if these records carry one."""
    hazard = recorded_hazard(molecule)
    if hazard is None:
        return None
    return HazardOut(label=hazard.label, note=hazard.note)


def _detail(molecule: Molecule) -> MoleculeDetailOut:
    return MoleculeDetailOut(
        **_summary(molecule).model_dump(),
        iupac_name=molecule.iupac_name,
        molecular_weight=molecule.molecular_weight,
        smiles=molecule.smiles,
        inchi_key=molecule.inchi_key,
        zh_name=_zh_name(molecule),
        en_name=_en_name(molecule),
        cas_aliases=sorted(alias.cas for alias in molecule.cas_aliases),
        descriptors=_molecule_descriptors(molecule),
        external_refs=[
            SourceRefOut(
                source=record.source.slug,
                external_id=record.external_id,
                match_method=record.match_method,
                raw_name=record.raw_name,
                raw_cas=record.raw_cas,
            )
            for record in molecule.source_records
            if record.source is not None
        ],
        hazard=_hazard_out(molecule),
        detection=[
            method_out(method)
            for method in detection_service.for_molecule(detection_service.load(), molecule.cas)
        ],
        receptor_activities=[
            ReceptorActivityOut(
                receptor=activity.receptor.symbol,
                receptor_name=activity.receptor.name,
                family=activity.receptor.family,
                assay=activity.assay,
                ec50_um=activity.ec50_um,
                efficacy=activity.efficacy,
                source=activity.source.slug if activity.source else None,
            )
            for activity in molecule.receptor_activities
        ],
        sensor_curves=[
            SensorCurveOut(
                device=curve.sensor.device,
                channel=curve.sensor.channel,
                sensor_type=curve.sensor.sensor_type,
                cas=molecule.cas,
                model=curve.model,
                params={str(k): v for k, v in curve.params.items()},
                r2=curve.r2,
                n_points=curve.n_points,
            )
            for curve in molecule.sensor_curves
        ],
    )


@router.get("", response_model=MoleculePageOut, summary="Search the cross-source index")
def list_molecules(
    session: SessionDep,
    q: str | None = Query(
        default=None,
        description=(
            "Free text: CAS number (or alias), name, InChIKey, molecular formula, "
            "SMILES fragment, or odor descriptor"
        ),
    ),
    descriptor: str | None = Query(
        default=None, description="Exact descriptor term, zh or en (e.g. vanilla)"
    ),
    concept: str | None = Query(
        default=None,
        description="Concept slug or any alias (e.g. floral, 花香): matches every term in it",
    ),
    category: str | None = Query(
        default=None,
        description=(
            "Whole scent family, by label (花香) or by any concept inside it (floral): "
            "matches every concept in the group"
        ),
    ),
    lang: str | None = Query(default=None, description="Restrict descriptor language: zh | en"),
    source: str | None = Query(default=None, description="Only molecules covered by this source"),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> MoleculePageOut:
    flt = MoleculeFilter(
        q=q,
        descriptor=descriptor,
        concept=concept,
        category=category,
        lang=lang,
        source=source,
        limit=limit,
        offset=offset,
    )
    molecules, total = search_molecules(session, flt)
    return MoleculePageOut(
        total=total,
        limit=limit,
        offset=offset,
        items=[_summary(molecule) for molecule in molecules],
    )


@router.get("/{cas}", response_model=MoleculeDetailOut, summary="Full record for one CAS number")
def get_molecule(cas: str, session: SessionDep) -> MoleculeDetailOut:
    normalized = extract_cas(cas) or cas.strip()
    molecule = find_molecule_by_cas(session, normalized)
    if molecule is None:
        raise HTTPException(status_code=404, detail=f"molecule '{cas}' not found")
    return _detail(molecule)


@router.get(
    "/{cas}/odour-neighbours",
    response_model=list[OdourNeighbourOut],
    summary="Molecules that smell like this one, and how far their structures are",
)
def get_odour_neighbours(
    cas: str,
    session: SessionDep,
    limit: int = Query(odour_similarity.DEFAULT_LIMIT, ge=1, le=50),
) -> list[OdourNeighbourOut]:
    """Odour similarity from the words the sources asserted, never from structure.

    The structure number travels with each row because the interesting answer is
    usually "same smell, 3% structural overlap" -- a caller that hides it is dropping
    the point of the endpoint.
    """
    normalized = extract_cas(cas) or cas.strip()
    molecule = find_molecule_by_cas(session, normalized)
    if molecule is None:
        raise HTTPException(status_code=404, detail=f"molecule '{cas}' not found")
    matches = odour_similarity.neighbours(session, molecule.cas, limit=limit)
    if not matches:
        return []
    rows = session.execute(
        select(Molecule.cas, Molecule.preferred_name).where(
            Molecule.cas.in_([match.cas for match in matches])
        )
    ).all()
    names = {str(row.cas): str(row.preferred_name) for row in rows}
    structural = similarity.similarities(session, molecule.cas, [m.cas for m in matches])
    return [
        OdourNeighbourOut(
            cas=match.cas,
            preferred_name=names.get(match.cas, match.cas),
            score=round(match.score, 4),
            structure_similarity=round(structural.get(match.cas, 0.0), 4),
            shared_concepts=[concept.slug for concept in match.shared],
        )
        for match in matches
    ]


@router.get(
    "/{cas}/structure.sdf",
    response_class=Response,
    summary="3D conformer as a mol block, for an interactive viewer",
    responses={200: {"content": {"chemical/x-mdl-molfile": {}}}},
)
def get_molecule_conformer(cas: str, session: SessionDep) -> Response:
    """Same conformer the static 3D drawing uses, with coordinates a viewer can turn."""
    normalized = extract_cas(cas) or cas.strip()
    molecule = find_molecule_by_cas(session, normalized)
    if molecule is None:
        raise HTTPException(status_code=404, detail=f"molecule '{cas}' not found")
    block = conformer_mol_block(molecule.smiles)
    if block is None:
        raise HTTPException(status_code=404, detail=f"no 3D conformer for '{cas}'")
    return Response(
        content=block,
        media_type="chemical/x-mdl-molfile",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get(
    "/{cas}/structure-pdb.sdf",
    response_class=Response,
    summary="Measured ligand coordinates from the PDB, as a mol block",
    responses={200: {"content": {"chemical/x-mdl-molfile": {}}}},
)
def get_molecule_measured_conformer(cas: str, request: Request, session: SessionDep) -> Response:
    """The X-ray conformation, when `pdb-structures` found one for this molecule."""
    normalized = extract_cas(cas) or cas.strip()
    molecule = find_molecule_by_cas(session, normalized)
    if molecule is None:
        raise HTTPException(status_code=404, detail=f"molecule '{cas}' not found")
    directory = Path(request.app.state.settings.experimental_dir)
    block = experimental_mol_block(directory, molecule.cas)
    if block is None:
        raise HTTPException(status_code=404, detail=f"no measured structure for '{cas}'")
    return Response(
        content=block,
        media_type="chemical/x-mdl-molfile",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get(
    "/{cas}/structure-3d.svg",
    response_class=Response,
    summary="3D ball-and-stick drawing for one CAS number",
    responses={200: {"content": {"image/svg+xml": {}}}},
)
def get_molecule_structure_3d(cas: str, session: SessionDep) -> Response:
    """Conformer generated here from the stored SMILES, then projected to SVG."""
    normalized = extract_cas(cas) or cas.strip()
    molecule = find_molecule_by_cas(session, normalized)
    if molecule is None:
        raise HTTPException(status_code=404, detail=f"molecule '{cas}' not found")
    svg = render_3d_svg(molecule.smiles)
    if svg is None:
        raise HTTPException(status_code=404, detail=f"no 3D conformer for '{cas}'")
    return Response(
        content=svg,
        media_type="image/svg+xml",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get(
    "/{cas}/structure.png",
    response_class=Response,
    summary="Square PNG for link previews",
    responses={200: {"content": {"image/png": {}}}},
)
def get_molecule_structure_png(cas: str, session: SessionDep) -> Response:
    """Social networks do not render SVG, so the OG image is a raster."""
    normalized = extract_cas(cas) or cas.strip()
    molecule = find_molecule_by_cas(session, normalized)
    if molecule is None:
        raise HTTPException(status_code=404, detail=f"molecule '{cas}' not found")
    png = render_png(molecule.smiles)
    if png is None:
        raise HTTPException(status_code=404, detail=f"no structure for '{cas}'")
    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get(
    "/{cas}/structure.svg",
    response_class=Response,
    summary="Structure drawing for one CAS number",
    responses={200: {"content": {"image/svg+xml": {}}}},
)
def get_molecule_structure(cas: str, session: SessionDep) -> Response:
    """Drawn here from the stored SMILES, so no third party's image is served."""
    normalized = extract_cas(cas) or cas.strip()
    molecule = find_molecule_by_cas(session, normalized)
    if molecule is None:
        raise HTTPException(status_code=404, detail=f"molecule '{cas}' not found")
    svg = render_svg(molecule.smiles)
    if svg is None:
        raise HTTPException(status_code=404, detail=f"no parsable structure for '{cas}'")
    return Response(
        content=svg,
        media_type="image/svg+xml",
        headers={"Cache-Control": "public, max-age=86400"},
    )
