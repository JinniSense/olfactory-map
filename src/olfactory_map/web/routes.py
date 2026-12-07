"""Server-rendered pages: search, molecule detail, receptors, vocabulary, status."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..api.deps import SessionDep
from ..ingest.adapters import adapter_metadata
from ..ingest.pubchem_odor import is_provisional_cas
from ..models import (
    Descriptor,
    DescriptorConcept,
    Molecule,
    MoleculeDescriptor,
    Receptor,
    ReceptorActivity,
    Source,
)
from ..services import coverage, dataset, detection, receptors, recipes, thresholds
from ..services.audit import audit
from ..services.contrast import contrasts
from ..services.experimental import index as lookup_experimental_index
from ..services.experimental import lookup as lookup_experimental
from ..services.experimental import mol_block as experimental_mol_block
from ..services.hazard import collect as collect_hazards
from ..services.hazard import recorded_hazard
from ..services.industries import detail as industry_detail
from ..services.industries import industries_for
from ..services.industries import overview as industry_overview
from ..services.merge import resolve_cas
from ..services.odour_similarity import neighbours as odour_neighbours
from ..services.search import (
    MoleculeFilter,
    concept_for_term,
    find_molecule_by_cas,
    resolve_category,
    resolve_concept_ids,
    search_molecules,
)
from ..services.similarity import Neighbour, neighbours, similarities
from ..services.stats import collect_stats
from ..services.structures import (
    contrast_ink,
    element_legend,
    element_style,
    heteroatom_key,
    heteroatoms,
    render_3d_svg,
    render_3d_svg_from_block,
    render_svg,
)
from ..services.unworded import CATEGORIES as UNWORDED_CATEGORIES
from ..services.unworded import collect as collect_unworded
from ..services.vocabulary import term_zh

TEMPLATES_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"
SERVICES_DIR = Path(__file__).parent.parent / "services"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


def _asset_version() -> str:
    """Cache-buster from the mtimes of what the pages serve.

    Without it a browser keeps the previous stylesheet -- and the previous conformer
    -- after a release, which makes fixes look broken until a hard refresh. The
    structure renderer is included because the mol block it serves changes with it.
    """
    stamps = []
    for path in (STATIC_DIR / "style.css", SERVICES_DIR / "structures.py"):
        try:
            stamps.append(int(path.stat().st_mtime))
        except OSError:  # pragma: no cover - both files always ship
            continue
    return str(max(stamps) if stamps else 0)


ASSET_VERSION = _asset_version()
templates.env.globals["asset_version"] = ASSET_VERSION

# Which navigation item the current URL belongs to. Detail pages belong to the section
# that lists them (a receptor page is still 受体, an industry page is still 行业), and a
# molecule page belongs to 检索, because that is the list it came out of.
_NAV_SECTIONS: tuple[tuple[str, str], ...] = (
    ("/receptors", "receptors"),
    ("/spectrum", "spectrum"),
    ("/vocabulary", "vocabulary"),
    # 气味相投 is reached from the word list and has no nav item of its own.
    ("/contrasts", "vocabulary"),
    ("/unworded", "unworded"),
    ("/hazard", "hazard"),
    ("/detection", "detection"),
    ("/thresholds", "thresholds"),
    ("/recipes", "recipes"),
    ("/industries", "industries"),
    ("/sources", "sources"),
    ("/status", "status"),
    # 关于 has no nav item: it is reached from the footer, so nothing lights up.
    ("/about", "about"),
)


def nav_section(path: str) -> str:
    """The nav item that should look current for this path."""
    for prefix, section in sorted(_NAV_SECTIONS, key=lambda item: -len(item[0])):
        if path == prefix or path.startswith(f"{prefix}/"):
            return section
    return "search"


templates.env.globals["nav_section"] = nav_section

router = APIRouter(include_in_schema=False, tags=["ui"])

PAGE_SIZE = 20


def _page_url(request: Request, offset: int) -> str:
    params = dict(request.query_params)
    params["offset"] = str(offset)
    return f"{request.url.path}?{urlencode(params)}"


def _absolute(request: Request, path: str) -> str:
    """Absolutise a path against the configured public address, when there is one.

    ``canonical`` and Open Graph need a full URL; the static build knows the host it
    will live on, the live server knows the host it is being asked on.
    """
    site = (request.app.state.settings.site_url or "").rstrip("/")
    return f"{site}{path}" if site else str(request.base_url).rstrip("/") + path


def _page_meta(
    request: Request, path: str, *, image: str | None = "/static/brand/banner.png"
) -> dict[str, str | None]:
    """Canonical address and preview image for one page.

    Pages that are not about one molecule share the site banner, so a link to the
    front page previews with the name and the logo instead of nothing.
    """
    return {
        "canonical": _absolute(request, path),
        "og_image": _absolute(request, image) if image else None,
    }


_DESCRIPTION = (
    "{total:,} 个气味分子按 CAS 对齐，配中文名、中英气味描述词、"
    "嗅觉受体证据与结构式，可检索、可下载。"
)


def _site_description(total: int) -> str:
    """The front page's preview text, with the size it is describing read live."""
    return "嗅图 · Olfactory Map：" + _DESCRIPTION.format(total=total)


def _molecule_description(
    molecule: Molecule, zh_name: str | None, en_name: str | None = None
) -> str:
    """What a search result or a share card should say about this molecule."""
    name = zh_name or molecule.preferred_name or molecule.cas
    # The English name is what a shared link gets indexed under, so it rides along.
    if en_name and en_name != name:
        name = f"{name}（{en_name}）"
    parts = [f"{name}（CAS {molecule.cas}）"]
    if molecule.formula:
        parts.append(f"分子式 {molecule.formula}")
    zh_terms = [
        link.descriptor.text for link in molecule.descriptor_links if link.descriptor.lang == "zh"
    ]
    en_terms = [
        link.descriptor.text for link in molecule.descriptor_links if link.descriptor.lang == "en"
    ]
    terms = list(dict.fromkeys(zh_terms or en_terms))[:6]
    if terms:
        parts.append("气味：" + "、".join(terms))
    evidence = len(molecule.receptor_activities)
    if evidence:
        parts.append(f"{evidence} 条受体证据")
    return " · ".join(parts)


def _neighbour_rows(
    session: Session,
    near: Sequence[Neighbour],
    measured: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Neighbours with the names a reader can recognise, in rank order."""
    if not near:
        return []
    rows = session.scalars(
        select(Molecule)
        .options(selectinload(Molecule.names))
        .where(Molecule.cas.in_([item.cas for item in near]))
    ).all()
    by_cas = {row.cas: row for row in rows}
    output: list[dict[str, Any]] = []
    for item in near:
        molecule = by_cas.get(item.cas)
        if molecule is None:  # pragma: no cover - the fingerprint came from this table
            continue
        zh = _preferred_name(molecule, "zh")
        output.append(
            {
                "cas": molecule.cas,
                "display_name": _lead_name(molecule, zh, _preferred_name(molecule, "en")),
                "zh_name": zh,
                "formula": molecule.formula,
                "score": round(item.score, 3),
                "percent": f"{item.score * 100:.0f}",
                "measured_pdb": getattr((measured or {}).get(molecule.cas), "pdb_id", None),
            }
        )
    return output


def _odour_rows(
    session: Session,
    molecule: Molecule,
    measured: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Molecules that share this one's odour words, with how far their shapes are.

    The structure percentage is what makes the list readable: "土质 霉味" shared at
    100% by a molecule whose fingerprint is 0% like this one is the whole argument of
    the index in a single row.
    """
    matches = odour_neighbours(session, molecule.cas)
    if not matches:
        return []
    rows = session.scalars(
        select(Molecule)
        .options(selectinload(Molecule.names))
        .where(Molecule.cas.in_([match.cas for match in matches]))
    ).all()
    by_cas = {row.cas: row for row in rows}
    structural = similarities(session, molecule.cas, [match.cas for match in matches])
    output: list[dict[str, Any]] = []
    for match in matches:
        found = by_cas.get(match.cas)
        if found is None:  # pragma: no cover - the index came from this table
            continue
        zh = _preferred_name(found, "zh")
        output.append(
            {
                "cas": found.cas,
                "display_name": _lead_name(found, zh, _preferred_name(found, "en")),
                "zh_name": zh,
                "formula": found.formula,
                "percent": f"{match.score * 100:.0f}",
                "structure_percent": f"{structural.get(found.cas, 0.0) * 100:.0f}",
                "shared": [{"zh": concept.zh, "slug": concept.slug} for concept in match.shared],
                "measured_pdb": getattr((measured or {}).get(found.cas), "pdb_id", None),
            }
        )
    return output


def _report_url(request: Request, molecule: Molecule, zh_name: str | None) -> str:
    """The prefilled "纠错" issue: the reader only has to say what is wrong.

    Everything needed to find the row again (CAS, both names, formula, the URL they
    were looking at) goes in the body, so a report cannot end up as "这个不对" with
    no way to tell which of 860 molecules it meant.
    """
    settings = request.app.state.settings
    base: str = settings.issue_url
    host = (settings.site_url or "").rstrip("/")
    page_url = f"{host}{request.url.path}" if host else str(request.url)
    body = "\n".join(
        [
            "**哪里不对**：（例如：中文名写错 / CAS 对不上 / 气味词有误 / 结构图画错）",
            "",
            "**应该是什么**：",
            "",
            "---",
            f"- CAS：{molecule.cas}",
            f"- 英文名：{molecule.preferred_name}",
            f"- 中文名：{zh_name or '（无）'}",
            f"- 分子式：{molecule.formula or '（无）'}",
            f"- 页面：{page_url}",
        ]
    )
    label = zh_name or molecule.preferred_name
    query = urlencode({"title": f"[数据纠错] {molecule.cas} {label}", "body": body})
    return f"{base}?{query}"


def _preferred_name(molecule: Molecule, lang: str) -> str | None:
    return next(
        (name.text for name in molecule.names if name.lang == lang and name.is_preferred), None
    )


def _lead_name(molecule: Molecule, zh_name: str | None, en_name: str | None = None) -> str:
    """The name a page or card leads with.

    Upstream leaves ``preferred_name`` as the bare CAS for the molecules whose trade
    name it never recorded, and a heading that only repeats the CAS says nothing, so
    a name we found elsewhere takes the lead there: English first (it is what a
    chemical is indexed under), the Chinese name after it.
    """
    preferred = (molecule.preferred_name or "").strip()
    if preferred and preferred != molecule.cas:
        return preferred
    return en_name or zh_name or preferred or molecule.cas


def _measured_structure(request: Request, cas: str) -> dict[str, Any] | None:
    """The X-ray conformation, when one was downloaded for this molecule.

    Rendered from the same SDF the viewer loads, so the still picture and the turning
    model cannot disagree, and labelled with the entry it came from -- a measured
    shape without its source is just another drawing.
    """
    settings = request.app.state.settings
    directory = Path(settings.experimental_dir)
    entry = lookup_experimental(directory, cas)
    if entry is None:
        return None
    block = experimental_mol_block(directory, cas)
    if block is None:
        return None
    return {
        "pdb_id": entry.pdb_id,
        "comp_id": entry.comp_id,
        "atoms": entry.atoms,
        "url": f"/api/v1/molecules/{cas}/structure-pdb.sdf?v={ASSET_VERSION}",
        "svg": render_3d_svg_from_block(block),
        "page": f"https://www.rcsb.org/structure/{entry.pdb_id}",
    }


def _measured_index(request: Request) -> dict[str, Any]:
    """Every molecule with measured coordinates, keyed by CAS.

    ``experimental.index`` caches on the index file's stamp, so a list of 2,000 cards
    costs one dictionary and no file reads. The index is what the badge on a card
    asks: is there a real, deposited structure behind this name?
    """
    return lookup_experimental_index(Path(request.app.state.settings.experimental_dir))


def _element_chip(symbol: str) -> dict[str, str]:
    name, color = element_style(symbol)
    return {"symbol": symbol, "zh": name, "color": color, "ink": contrast_ink(color)}


def _element_chips(smiles: str | None) -> list[dict[str, str]]:
    """The heteroatoms of a molecule, ready for a chip in a card or a table cell."""
    return [_element_chip(symbol) for symbol, _name, _color in heteroatoms(smiles)]


def _card_keys(molecule: Molecule) -> str:
    """What a free-text search looks at, lowercased into one string.

    The static build filters cards in the browser, so the text the server would have
    matched has to travel with the card: names in both languages, formula, InChIKey
    and the descriptor terms.
    """
    parts = [molecule.preferred_name or "", molecule.cas, molecule.formula or ""]
    parts.append(molecule.inchi_key or "")
    # Both languages: PubChem's name is what an English search will type, the Chinese
    # name what a Chinese one will.
    parts.extend(name.text for name in molecule.names)
    parts.extend(link.descriptor.text for link in molecule.descriptor_links)
    return " ".join(part for part in parts if part).lower()


def _card(molecule: Molecule, measured: Mapping[str, Any] | None = None) -> dict[str, Any]:
    zh = [
        link.descriptor.text for link in molecule.descriptor_links if link.descriptor.lang == "zh"
    ]
    en = [
        link.descriptor.text for link in molecule.descriptor_links if link.descriptor.lang == "en"
    ]
    # A search for an alias (酱油酮) hits two isomers, so the card has to say which
    # one it is -- the English name alone does not settle it.
    zh_name = _preferred_name(molecule, "zh")
    en_name = _preferred_name(molecule, "en")
    entry = (measured or {}).get(molecule.cas)
    return {
        "cas": molecule.cas,
        "preferred_name": molecule.preferred_name,
        "display_name": _lead_name(molecule, zh_name, en_name),
        "zh_name": zh_name,
        "en_name": en_name,
        # Not "keys": a card is a dict, and ``molecule.keys`` is the dict method.
        "search_keys": _card_keys(molecule),
        # The concept filters run in the browser on the static site, so each card
        # carries the slugs (and the categories they belong to) it answers to.
        "concept_slugs": sorted(
            {
                link.descriptor.concept.slug
                for link in molecule.descriptor_links
                if link.descriptor.concept
            }
        ),
        "categories": sorted(
            {
                concept.category
                for link in molecule.descriptor_links
                if (concept := link.descriptor.concept) and concept.category
            }
        ),
        "langs": sorted({link.descriptor.lang for link in molecule.descriptor_links}),
        # A thiol and an alcohol smell nothing alike even with the same skeleton, so
        # the heteroatoms belong on the card, not only in the 3D legend.
        "elements": _element_chips(molecule.smiles),
        "formula": molecule.formula,
        "descriptors_zh": list(dict.fromkeys(zh))[:6],
        "descriptors_en": list(dict.fromkeys(en))[:6],
        "source_slugs": sorted({r.source.slug for r in molecule.source_records if r.source}),
        "receptor_count": len(molecule.receptor_activities),
        # A deposited X-ray entry means the shape on the detail page is measured, not
        # generated -- worth a badge wherever the molecule is listed, because it is the
        # one distinction a reader cannot see from the name.
        "measured_pdb": getattr(entry, "pdb_id", None),
        "hazard": recorded_hazard(molecule),
    }


def _descriptor_groups(molecule: Molecule) -> list[dict[str, Any]]:
    """One group per concept, holding the language variants that were recorded."""
    groups: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for link in molecule.descriptor_links:
        descriptor = link.descriptor
        concept = descriptor.concept
        key = concept.slug if concept else "—"
        group = groups.get(key)
        if group is None:
            group = {
                "concept": concept.slug if concept else None,
                "category": concept.category if concept else None,
                "entries": {},
            }
            groups[key] = group
            order.append(key)
        entry = group["entries"].setdefault(
            (descriptor.lang, descriptor.text),
            {
                "lang": descriptor.lang,
                "text": descriptor.text,
                # The Chinese word for this very term ("paint" -> 油漆味), not the
                # concept name it is filed under (化学); showing the latter as if it
                # were a translation reads as a wrong translation.
                "zh": term_zh(descriptor.text) if descriptor.lang == "en" else None,
                "sources": set(),
            },
        )
        if link.source is not None:
            entry["sources"].add(link.source.slug)

    result: list[dict[str, Any]] = []
    for key in order:
        group = groups[key]
        entries = list(group["entries"].values())
        entries.sort(key=lambda entry: (entry["lang"] != "zh", entry["text"]))
        for entry in entries:
            entry["sources"] = sorted(entry["sources"])
        result.append({**group, "entries": entries})
    return result


def _concept_label(session: SessionDep, term: str) -> str | None:
    concept_ids = resolve_concept_ids(session, term)
    if not concept_ids:
        return None
    concept = session.scalar(
        select(DescriptorConcept).where(DescriptorConcept.id == concept_ids[0])
    )
    if concept is None:
        return None
    return f"{concept.category or concept.slug} ({concept.slug})"


@router.get("/", response_class=HTMLResponse, name="search_page")
def search_page(
    request: Request,
    session: SessionDep,
    q: str | None = None,
    concept: str | None = None,
    whole_family: str | None = None,
    descriptor: str | None = None,
    lang: str | None = None,
    source: str | None = None,
    offset: int = 0,
    limit: int = PAGE_SIZE,
) -> HTMLResponse:
    # "Same family" turns the selected concept into its category, so 花香 reaches
    # 紫罗兰 as well; without it the search stays on the one concept.
    family = bool(whole_family) and bool(concept)
    # The static build asks for every match at once and filters in the browser; a
    # page size above the catalogue is how it gets there.
    page_size = max(limit, 1)
    flt = MoleculeFilter(
        q=q or None,
        concept=None if family else (concept or None),
        category=concept if family else None,
        descriptor=descriptor or None,
        lang=lang or None,
        source=source or None,
        limit=page_size,
        offset=max(offset, 0),
    )
    molecules, total = search_molecules(session, flt)
    measured = _measured_index(request)

    concepts = session.scalars(
        select(DescriptorConcept).order_by(DescriptorConcept.category, DescriptorConcept.slug)
    ).all()
    # A word the vocabulary knows answered with its concept; say so, or the reader will
    # wonder why 果香 returned 245 molecules that do not contain the string.
    matched = concept_for_term(session, q) if q else None
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "items": [_card(molecule, measured) for molecule in molecules],
            "total": total,
            "description": _site_description(
                session.scalar(select(func.count()).select_from(Molecule)) or 0
            ),
            "page_meta": _page_meta(request, "/"),
            "query": {
                "q": q,
                "concept": concept,
                "whole_family": whole_family,
                "descriptor": descriptor,
                "lang": lang,
                "source": source,
                "offset": flt.offset,
            },
            "concepts": concepts,
            "concept_map": {item.slug: item.category or "" for item in concepts},
            "term_map": {
                normalized: slug
                for normalized, slug in session.execute(
                    select(Descriptor.normalized, DescriptorConcept.slug)
                    .join(DescriptorConcept, DescriptorConcept.id == Descriptor.concept_id)
                    .order_by(Descriptor.normalized)
                ).all()
            },
            "q_concept": matched.slug if matched else None,
            "q_concept_label": (matched.category or matched.slug) if matched else None,
            "sources": [
                {"slug": row.slug, "name": row.name}
                for row in session.scalars(select(Source).order_by(Source.slug))
            ],
            "concept_label": _concept_label(session, concept) if concept else None,
            "family_label": resolve_category(session, concept) if family and concept else None,
            "prev_url": (
                _page_url(request, max(flt.offset - page_size, 0)) if flt.offset else None
            ),
            "next_url": (
                _page_url(request, flt.offset + page_size)
                if flt.offset + page_size < total
                else None
            ),
        },
    )


@router.get("/molecules/{cas}", response_class=HTMLResponse, name="molecule_page")
def molecule_page(request: Request, cas: str, session: SessionDep) -> HTMLResponse:
    resolved = resolve_cas(session, cas.strip())
    if resolved is None:
        raise HTTPException(status_code=404, detail=f"molecule '{cas}' not found")
    molecule = find_molecule_by_cas(session, resolved.cas)
    if molecule is None:  # pragma: no cover - resolve_cas just found it
        raise HTTPException(status_code=404, detail=f"molecule '{cas}' not found")

    zh_name = _preferred_name(molecule, "zh")
    en_name = _preferred_name(molecule, "en")

    return templates.TemplateResponse(
        request,
        "molecule.html",
        {
            "description": _molecule_description(molecule, zh_name, en_name),
            "neighbours": _neighbour_rows(
                session, neighbours(session, molecule.cas), _measured_index(request)
            ),
            "odour_neighbours": _odour_rows(session, molecule, _measured_index(request)),
            "page_meta": _page_meta(
                request,
                f"/molecules/{molecule.cas}",
                image=(
                    f"/api/v1/molecules/{molecule.cas}/structure.png" if molecule.smiles else None
                ),
            ),
            "molecule": {
                "cas": molecule.cas,
                "preferred_name": molecule.preferred_name,
                "display_name": _lead_name(molecule, zh_name, en_name),
                "zh_name": zh_name,
                "en_name": en_name,
                "report_url": _report_url(request, molecule, zh_name),
                # The reviewed aliases and the note explaining them are the answer to
                # "why is this name here"; without them the page shows a name nobody
                # can check (酱油酮 on two furanone isomers).
                "zh_aliases": sorted(
                    name.text
                    for name in molecule.names
                    if name.lang == "zh" and not name.is_preferred
                ),
                "zh_note": next(
                    (
                        name.note
                        for name in molecule.names
                        if name.lang == "zh" and name.is_preferred and name.note
                    ),
                    None,
                ),
                "iupac_name": molecule.iupac_name,
                # A record PubChem gave no CAS number for: the identifier on the page
                # is a placeholder, and saying so is better than looking authoritative.
                "provisional_cas": is_provisional_cas(molecule.cas),
                "industries": industries_for(session, molecule.id),
                "formula": molecule.formula,
                "molecular_weight": molecule.molecular_weight,
                "smiles": molecule.smiles,
                "structure_svg": render_svg(molecule.smiles),
                "structure_3d_svg": render_3d_svg(molecule.smiles),
                "conformer_url": (
                    f"/api/v1/molecules/{molecule.cas}/structure.sdf?v={ASSET_VERSION}"
                ),
                "measured": _measured_structure(request, molecule.cas),
                # What kind of instrument answers for this molecule -- knowledge from
                # datasheets, not a measurement; the index has none of the latter.
                "detection": detection.for_molecule(detection.load(), molecule.cas),
                # Two HSDB numbers: what a nose needs, and what a worker may breathe.
                "thresholds": thresholds.reading_for(thresholds.load(), molecule.cas),
                # Composite smells this molecule takes part in, with the part it plays.
                "recipes": [
                    {"slug": recipe.slug, "name": recipe.name_zh, "role": component.role}
                    for recipe, component in recipes.for_molecule(recipes.load(), molecule.cas)
                ],
                "hazard": recorded_hazard(molecule),
                # The upstream sentence ("Suffocating odor"), shown as written: a
                # molecule the concept vocabulary cannot name still has a smell.
                "source_smell": next(
                    (
                        str((record.payload or {}).get("smell") or "")
                        for record in molecule.source_records
                        if (record.payload or {}).get("smell")
                    ),
                    None,
                ),
                "structure_elements": [
                    {"symbol": symbol, "zh": zh, "color": color}
                    for symbol, zh, color in element_legend(molecule.smiles)
                ],
                "structure_colors": {
                    symbol: color for symbol, _zh, color in element_legend(molecule.smiles)
                },
                "inchi_key": molecule.inchi_key,
                "cas_aliases": sorted(alias.cas for alias in molecule.cas_aliases),
                "external_refs": [
                    {
                        "source": record.source.slug if record.source else "?",
                        "external_id": record.external_id,
                        "match_method": record.match_method,
                        "raw_name": record.raw_name,
                        # HSDB records what the substance smells like in words; that
                        # sentence survives even when no concept word does.
                        "smell": str((record.payload or {}).get("smell") or "") or None,
                        "url": str((record.payload or {}).get("source_url") or "") or None,
                    }
                    for record in molecule.source_records
                ],
                "receptor_activities": [
                    {
                        "symbol": activity.receptor.symbol,
                        "family": activity.receptor.family,
                        "species": activity.receptor.species,
                        "assay": activity.assay,
                        "ec50_um": activity.ec50_um,
                        "source": activity.source.slug if activity.source else None,
                    }
                    for activity in molecule.receptor_activities
                ],
                "sensor_curves": [
                    {
                        "device": curve.sensor.device,
                        "channel": curve.sensor.channel,
                        "sensor_type": curve.sensor.sensor_type,
                        "model": curve.model,
                        "a": curve.params.get("a"),
                        "b": curve.params.get("b"),
                        "r2": curve.r2,
                        "n_points": curve.n_points,
                    }
                    for curve in molecule.sensor_curves
                ],
            },
            "descriptor_groups": _descriptor_groups(molecule),
        },
    )


@router.get("/receptors", response_class=HTMLResponse, name="receptors_page")
def receptors_page(
    request: Request,
    session: SessionDep,
    q: str | None = None,
    species: str | None = None,
) -> HTMLResponse:
    counts = dict(
        session.execute(
            select(ReceptorActivity.receptor_id, func.count(ReceptorActivity.id)).group_by(
                ReceptorActivity.receptor_id
            )
        ).all()
    )
    # What the ligands of each receptor are made of. A receptor that only ever answers
    # to alcohols looks like an oxygen receptor; the ones that answer to thiols do not.
    # One join over 862 activities, so this costs nothing to show.
    by_receptor: dict[int, set[str]] = {}
    for receptor_id, smiles in session.execute(
        select(ReceptorActivity.receptor_id, Molecule.smiles).join(
            Molecule, Molecule.id == ReceptorActivity.molecule_id
        )
    ).all():
        found = by_receptor.setdefault(int(receptor_id), set())
        found.update(symbol for symbol, _name, _color in heteroatoms(smiles))
    stmt = select(Receptor).order_by(Receptor.symbol)
    if q:
        stmt = stmt.where(Receptor.symbol.ilike(f"%{q.strip()}%"))
    if species:
        stmt = stmt.where(Receptor.species == species)
    rows = [
        {
            "symbol": receptor.symbol,
            "family": receptor.family,
            "species": receptor.species,
            "activities": int(counts.get(receptor.id, 0)),
            "elements": [
                _element_chip(symbol)
                for symbol in sorted(by_receptor.get(receptor.id, set()), key=heteroatom_key)
            ],
        }
        for receptor in session.scalars(stmt)
    ]
    all_species = sorted(
        {row for row in session.scalars(select(Receptor.species).distinct()) if row}
    )
    return templates.TemplateResponse(
        request,
        "receptors.html",
        {
            "receptors": rows,
            "query": {"q": q, "species": species},
            "species": all_species,
            "description": (
                f"嗅觉受体索引：{len(rows)} 个受体，逐个列出它们响应的气味分子与实验证据。"
            ),
            "page_meta": _page_meta(request, "/receptors"),
        },
    )


@router.get("/spectrum", response_class=HTMLResponse, name="spectrum_page")
def spectrum_page(request: Request, session: SessionDep) -> HTMLResponse:
    """What the molecules each receptor answers to smell like.

    The receptor itself has no odour; this is the only statement the data supports.
    Every reading is given as a lift against the whole catalogue, because "fruity" is
    the commonest word in the index and would otherwise make every receptor look alike.
    """
    spectra = receptors.load(session)
    rows = _spectrum_rows(spectra)
    return templates.TemplateResponse(
        request,
        "spectrum.html",
        {
            "spectra": rows,
            "readings": sum(len(spectrum.readings) for spectrum in spectra),
            "described": sum(spectrum.described for spectrum in spectra),
            "description": (
                f"受体气味谱：{len(rows)} 个受体的配体气味分布，按概念统计并与整个索引的背景"
                "比例相比得出富集倍数——受体本身没有味道，能说的只是它的配体闻起来像什么。"
            ),
            "page_meta": _page_meta(request, "/spectrum"),
        },
    )


def _spectrum_rows(spectra: list[receptors.Spectrum]) -> list[dict[str, object]]:
    return [
        {
            "symbol": spectrum.symbol,
            "family": spectrum.family,
            "species": spectrum.species,
            "ligands": spectrum.ligands,
            "described": spectrum.described,
            "readings": [
                {
                    "concept": reading.concept,
                    "category": reading.category or reading.concept,
                    "ligands": reading.ligands,
                    "share": round(reading.share * 100),
                    "lift": round(reading.lift, 1),
                }
                for reading in spectrum.readings
            ],
        }
        for spectrum in spectra
    ]


@router.get("/receptors/{symbol}", response_class=HTMLResponse, name="receptor_page")
def receptor_page(request: Request, symbol: str, session: SessionDep) -> HTMLResponse:
    receptor = session.scalar(select(Receptor).where(Receptor.symbol == symbol))
    if receptor is None:
        raise HTTPException(status_code=404, detail=f"receptor '{symbol}' not found")

    rows = session.execute(
        select(ReceptorActivity, Molecule)
        .join(Molecule, Molecule.id == ReceptorActivity.molecule_id)
        .where(ReceptorActivity.receptor_id == receptor.id)
        .order_by(Molecule.preferred_name)
    ).all()
    measured = _measured_index(request)
    molecules = [
        {
            "cas": molecule.cas,
            "preferred_name": molecule.preferred_name,
            "formula": molecule.formula,
            "elements": _element_chips(molecule.smiles),
            "assay": activity.assay,
            "ec50_um": activity.ec50_um,
            "measured_pdb": getattr(measured.get(molecule.cas), "pdb_id", None),
        }
        for activity, molecule in rows
    ]
    # The same spectrum as /spectrum, when this receptor has enough described ligands
    # to say anything at all; a receptor tested with two molecules gets no block rather
    # than a claim built on two molecules.
    own = next(
        (item for item in _spectrum_rows(receptors.load(session)) if item["symbol"] == symbol),
        None,
    )
    return templates.TemplateResponse(
        request,
        "receptor.html",
        {
            "receptor": {
                "symbol": receptor.symbol,
                "family": receptor.family,
                "species": receptor.species,
                "name": receptor.name,
            },
            "molecules": molecules,
            "spectrum": own,
            "description": (
                f"{receptor.symbol}（{receptor.species}）响应的 {len(molecules)} 个气味分子，"
                "含实验类型与 EC50。"
            ),
            "page_meta": _page_meta(request, f"/receptors/{receptor.symbol}"),
        },
    )


@router.get("/vocabulary", response_class=HTMLResponse, name="vocabulary_page")
def vocabulary_page(request: Request, session: SessionDep) -> HTMLResponse:
    concepts = session.scalars(
        select(DescriptorConcept)
        .options(selectinload(DescriptorConcept.descriptors))
        .order_by(DescriptorConcept.category, DescriptorConcept.slug)
    ).all()
    usage = dict(
        session.execute(
            select(
                Descriptor.concept_id,
                func.count(func.distinct(MoleculeDescriptor.molecule_id)),
            )
            .join(MoleculeDescriptor, MoleculeDescriptor.descriptor_id == Descriptor.id)
            .where(Descriptor.concept_id.is_not(None))
            .group_by(Descriptor.concept_id)
        ).all()
    )
    # Which heteroatoms the molecules behind each concept carry: "meaty" is mostly
    # sulfur and nitrogen, "floral" mostly oxygen. That contrast is the point of the
    # vocabulary page, and it is one query away.
    by_concept: dict[int, set[str]] = {}
    for concept_id, smiles in session.execute(
        select(Descriptor.concept_id, Molecule.smiles)
        .join(MoleculeDescriptor, MoleculeDescriptor.descriptor_id == Descriptor.id)
        .join(Molecule, Molecule.id == MoleculeDescriptor.molecule_id)
        .where(Descriptor.concept_id.is_not(None))
    ).all():
        if concept_id is None:
            continue
        found = by_concept.setdefault(int(concept_id), set())
        found.update(symbol for symbol, _zh, _color in heteroatoms(smiles))
    rows: list[dict[str, Any]] = []
    alias_count = 0
    for concept in concepts:
        zh = sorted(
            descriptor.text for descriptor in concept.descriptors if descriptor.lang == "zh"
        )
        en = sorted(
            descriptor.text for descriptor in concept.descriptors if descriptor.lang == "en"
        )
        alias_count += len(zh) + len(en)
        rows.append(
            {
                "slug": concept.slug,
                "category": concept.category,
                "zh": zh,
                "en": en,
                "molecule_count": int(usage.get(concept.id, 0)),
                "elements": [
                    _element_chip(symbol)
                    for symbol in sorted(by_concept.get(concept.id, set()), key=heteroatom_key)
                ],
            }
        )
    return templates.TemplateResponse(
        request,
        "vocabulary.html",
        {
            "concepts": rows,
            "alias_count": alias_count,
            "description": (
                f"气味概念词表：{len(rows)} 个概念、{alias_count} 个中英描述词，"
                "每个词标出覆盖的分子数。"
            ),
            "page_meta": _page_meta(request, "/vocabulary"),
        },
    )


@router.get("/contrasts", response_class=HTMLResponse, name="contrasts_page")
def contrasts_page(request: Request, session: SessionDep) -> HTMLResponse:
    """Same word, different molecule: the least alike pair inside each odour concept."""
    pairs = contrasts(session)
    involved = sorted({pair.a for pair in pairs} | {pair.b for pair in pairs})
    molecules = {
        molecule.cas: molecule
        for molecule in session.scalars(
            select(Molecule).options(selectinload(Molecule.names)).where(Molecule.cas.in_(involved))
        )
    }

    def side(cas: str) -> dict[str, Any] | None:
        molecule = molecules.get(cas)
        if molecule is None:  # pragma: no cover - the pair came from this table
            return None
        return {
            "cas": cas,
            "name": _lead_name(
                molecule,
                _preferred_name(molecule, "zh"),
                _preferred_name(molecule, "en"),
            ),
            "zh_name": _preferred_name(molecule, "zh"),
            "formula": molecule.formula,
            "elements": _element_chips(molecule.smiles),
            "structure_svg": render_svg(molecule.smiles),
        }

    rows = [
        {
            "concept": pair.concept,
            "category": pair.category,
            "members": pair.members,
            "score": pair.score,
            "percent": f"{pair.score * 100:.0f}",
            "terms": pair.terms,
            "left": side(pair.a),
            "right": side(pair.b),
        }
        for pair in pairs
    ]
    return templates.TemplateResponse(
        request,
        "contrasts.html",
        {
            "contrasts": rows,
            "description": (
                f"气味相投、结构不像：{len(rows)} 个气味概念里最不相似的一对分子，"
                "结构相似度用 Morgan 指纹与 Tanimoto 计算。"
            ),
            "page_meta": _page_meta(request, "/contrasts"),
        },
    )


@router.get("/industries", response_class=HTMLResponse, name="industries_page")
def industries_page(request: Request, session: SessionDep) -> HTMLResponse:
    """Where a smell meets a trade: every industry and what its process steps release."""
    rows = industry_overview(session)
    return templates.TemplateResponse(
        request,
        "industries.html",
        {
            "industries": rows,
            "total_links": sum(row.molecules for row in rows),
            "description": (
                f"{len(rows)} 个行业、{sum(row.steps for row in rows)} 个工艺环节，"
                "把同一批气味分子放回它们真正出现的地方。"
            ),
            "page_meta": _page_meta(request, "/industries"),
        },
    )


@router.get("/industries/{slug}", response_class=HTMLResponse, name="industry_page")
def industry_page(request: Request, session: SessionDep, slug: str) -> HTMLResponse:
    found = industry_detail(session, slug)
    if found is None:
        raise HTTPException(status_code=404, detail=f"未知行业：{slug}")
    industry, steps = found
    measured = _measured_index(request)
    return templates.TemplateResponse(
        request,
        "industry.html",
        {
            "industry": {
                "slug": industry.slug,
                "name_zh": industry.name_zh,
                "name_en": industry.name_en,
                "summary": industry.summary,
                "reference": industry.reference,
            },
            "steps": [
                {
                    "role": step.role,
                    "molecules": [
                        {
                            "cas": molecule.cas,
                            "name": molecule.name,
                            "zh_name": molecule.zh_name,
                            "descriptors": [
                                {
                                    "term": chip.term,
                                    "zh": chip.zh,
                                    "concept": chip.concept,
                                }
                                for chip in molecule.descriptors
                            ],
                            "smell": molecule.smell,
                            "note": molecule.note,
                            "elements": [_element_chip(symbol) for symbol in molecule.elements],
                            "measured_pdb": getattr(measured.get(molecule.cas), "pdb_id", None),
                        }
                        for molecule in step.molecules
                    ],
                }
                for step in steps
            ],
            "description": (
                f"{industry.name_zh}：{industry.summary or ''}".strip()
                + f"（{sum(len(step.molecules) for step in steps)} 个气味分子）"
            ),
            "page_meta": _page_meta(request, f"/industries/{industry.slug}"),
        },
    )


@router.get("/about", response_class=HTMLResponse, name="about_page")
def about_page(request: Request, session: SessionDep) -> HTMLResponse:
    """What this index is, and what it refuses to be.

    The front page is a search box, which answers "where is molecule X" and nothing
    else. A reader arriving from a citation needs the map first: which layer of "smell"
    each part speaks from, what every page is for, and how to cite it. Coverage per
    layer stays on /status -- that page owns the denominator question.
    """
    stats = collect_stats(session)
    links = session.scalar(select(func.count()).select_from(MoleculeDescriptor)) or 0
    return templates.TemplateResponse(
        request,
        "about.html",
        {
            "size": {
                "molecules": stats.molecules,
                "sources": sum(1 for entry in stats.sources if entry.records),
                "multi_source": stats.multi_source_molecules,
                "descriptors": stats.descriptors,
                "concepts": stats.concepts,
                "links": links,
                "receptors": stats.receptors,
                "evidence": stats.receptor_activities,
            },
            "concept_doi": dataset.CONCEPT_DOI,
            "version_doi": dataset.VERSION_DOI,
            "description": (
                "嗅图是什么：跨库气味索引的对齐方式、四层模型、每一页回答的问题、"
                "检索怎么工作，以及引用与许可。"
            ),
            "page_meta": _page_meta(request, "/about"),
        },
    )


@router.get("/sources", response_class=HTMLResponse, name="sources_page")
def sources_page(request: Request, session: SessionDep) -> HTMLResponse:
    """Where the data comes from, and on what terms.

    ``GET /api/v1/sources`` answers the same question for programs; this is the page a
    person reads before citing the index -- including the adapters that exist but were
    never ingested, so "why is X not here" has an answer.
    """
    indexed = {source.slug: source for source in session.scalars(select(Source))}
    counts = {entry.slug: entry for entry in collect_stats(session).sources}
    rows = []
    for meta in adapter_metadata():
        source = indexed.get(str(meta["slug"]))
        entry = counts.get(str(meta["slug"]))
        rows.append(
            {
                "slug": meta["slug"],
                "name": source.name if source else meta["name"],
                "url": (source.url if source else meta["url"]) or "",
                "license_note": (source.license_note if source else meta["license_note"]) or "",
                "records": entry.records if entry else 0,
                "matched": entry.matched if entry else 0,
            }
        )
    rows.sort(key=lambda row: (-int(row["records"]), str(row["slug"])))
    in_use = sum(1 for row in rows if row["records"])
    return templates.TemplateResponse(
        request,
        "sources.html",
        {
            "sources": rows,
            "in_use": in_use,
            "description": (
                f"数据来源与许可：{in_use} 个来源已入库，另有 {len(rows) - in_use} 个适配器可导入。"
                "上游记录不随本索引再分发。"
            ),
            "page_meta": _page_meta(request, "/sources"),
        },
    )


@router.get("/unworded", response_class=HTMLResponse, name="unworded_page")
def unworded_page(request: Request, session: SessionDep) -> HTMLResponse:
    """The records whose upstream sentence describes an odour without naming one.

    This page exists because a missing descriptor looks like missing work. It is not:
    ``MILD ODOR`` and ``CHARACTERISTIC ODOR`` say nothing a vocabulary word could
    honestly stand for, and the page shows exactly which sentences were involved so a
    reader can check the claim instead of trusting it.
    """
    report = collect_unworded(session)
    return templates.TemplateResponse(
        request,
        "unworded.html",
        {
            "report": report,
            "categories": [
                {
                    "slug": slug,
                    "name": name,
                    "total": report.total(slug),
                    "groups": report.of(slug),
                }
                for slug, name in UNWORDED_CATEGORIES
            ],
            "description": (
                f"上游只给了评价、没给味道的 {report.molecules} 个分子："
                "HSDB 写的是「淡」「有特征」「好闻」，不是知觉，所以本库不给它们编造气味词。"
            ),
            "page_meta": _page_meta(request, "/unworded"),
        },
    )


@router.get("/hazard", response_class=HTMLResponse, name="hazard_page")
def hazard_page(request: Request, session: SessionDep) -> HTMLResponse:
    """The odourless gases, grouped by how they hurt.

    Kept as a page of its own rather than a search filter: the layer answers a
    different question from the rest of the index ("what must an e-nose be pointed
    at", not "what does this smell like"), and it is small enough to read in full.
    """
    report = collect_hazards(session)
    return templates.TemplateResponse(
        request,
        "hazard.html",
        {
            "report": report,
            "description": (
                f"闻不到却会伤人的 {report.total} 个分子："
                "上游只写了一行 Odorless，本库把它们单列一层，写明危害与职业限值。"
            ),
            "page_meta": _page_meta(request, "/hazard"),
        },
    )


@router.get("/detection", response_class=HTMLResponse, name="detection_page")
def detection_page(request: Request, session: SessionDep) -> HTMLResponse:
    """Which instrument answers for which molecule, and what it cannot tell apart.

    The sensor axis holds measurements, and the index has none. This page is the honest
    half of that axis: instrument classes from public datasheets and standard methods,
    with the span, the resolution and the cross-interferences those documents state.
    """
    methods = detection.load()
    groups = detection.by_principle(methods)
    names = _molecule_names(session, {method.cas for method in methods})
    lab_only = {method.cas for method in methods if method.principle in detection.LAB_ONLY} - {
        method.cas for method in methods if method.principle not in detection.LAB_ONLY
    }
    return templates.TemplateResponse(
        request,
        "detection.html",
        {
            "groups": [
                {
                    "principle": group.principle,
                    "count": group.count,
                    "molecules": group.molecules,
                    "methods": [
                        {
                            "cas": method.cas,
                            "name": names.get(method.cas, {}).get("name", method.cas),
                            "zh": names.get(method.cas, {}).get("zh"),
                            "device": method.device,
                            "span": method.span,
                            "resolution": method.resolution,
                            "interference": method.interference,
                            "note": method.note,
                            "reference": method.reference,
                        }
                        for method in group.methods
                    ],
                }
                for group in groups
            ],
            "total": len(methods),
            "molecules": len({method.cas for method in methods}),
            "lab_only": len(lab_only),
            "onsite": len({method.cas for method in methods}) - len(lab_only),
            "description": (
                f"{len({m.cas for m in methods})} 个分子能怎么测："
                "按仪器类别列出量程、分辨率与交叉干扰，来源是数据手册与标准方法。"
            ),
            "page_meta": _page_meta(request, "/detection"),
        },
    )


@router.get("/thresholds", response_class=HTMLResponse, name="thresholds_page")
def thresholds_page(request: Request, session: SessionDep) -> HTMLResponse:
    """Whether the smell arrives before the exposure limit.

    Two HSDB numbers, one ratio: below 1 the nose is a warning device, above 1 it is
    useless exactly when it matters. The page leads with the failures.
    """
    readings = thresholds.load()
    groups = thresholds.grouped(readings)
    counts = thresholds.counts(readings)
    names = _molecule_names(session, set(readings))
    return templates.TemplateResponse(
        request,
        "thresholds.html",
        {
            "groups": [
                {
                    "verdict": group.verdict,
                    "label": group.label,
                    "count": group.count,
                    "rows": [
                        {
                            "cas": reading.cas,
                            "name": names.get(reading.cas, {}).get("name", reading.cas),
                            "zh": names.get(reading.cas, {}).get("zh"),
                            "odour": reading.odour,
                            "odour_bound": reading.odour_bound,
                            "limit": reading.limit,
                            "ratio": reading.ratio,
                            "odour_text": reading.odour_text,
                            "limit_text": reading.limit_text,
                            "odour_url": reading.odour_url,
                        }
                        for reading in group.readings
                    ],
                }
                for group in groups
            ],
            "counts": counts,
            "description": (
                f"嗅觉阈值与职业限值的对照：{counts['paired']} 个分子两个数都有，"
                f"其中 {counts['late']} 个闻到的时候已经超限。"
            ),
            "page_meta": _page_meta(request, "/thresholds"),
        },
    )


@router.get("/recipes", response_class=HTMLResponse, name="recipes_page")
def recipes_page(request: Request, session: SessionDep) -> HTMLResponse:
    """Composite smells broken into the molecules the index already holds.

    "Old book smell" is not searchable, but vanillin, benzaldehyde, furfural and
    1-octen-3-ol are. Each recipe says what each molecule contributes, and where the
    claim comes from -- no percentages, because nobody measured them here.
    """
    items = recipes.load()
    names = _molecule_names(session, {cas for recipe in items for cas in recipe.cas_numbers})
    return templates.TemplateResponse(
        request,
        "recipes.html",
        {
            "recipes": [
                {
                    "slug": recipe.slug,
                    "name": recipe.name_zh,
                    "summary": recipe.summary,
                    "reference": recipe.reference,
                    "count": recipe.count,
                    "components": [
                        {
                            "cas": component.cas,
                            "name": names.get(component.cas, {}).get("name", component.name),
                            "zh": names.get(component.cas, {}).get("zh"),
                            "role": component.role,
                            "note": component.note,
                        }
                        for component in recipe.components
                    ],
                }
                for recipe in items
            ],
            "total": len(items),
            "molecules": len({cas for recipe in items for cas in recipe.cas_numbers}),
            "description": (
                f"{len(items)} 个复合气味拆成索引里的分子：旧书味、雨后土味、爆米花、割草……"
                "每个成分标出角色与依据，不编比例。"
            ),
            "page_meta": _page_meta(request, "/recipes"),
        },
    )


def _molecule_names(session: Session, cas_numbers: set[str]) -> dict[str, dict[str, str | None]]:
    """Names for the detection table, without loading the whole index."""
    if not cas_numbers:
        return {}
    rows = session.scalars(
        select(Molecule).options(selectinload(Molecule.names)).where(Molecule.cas.in_(cas_numbers))
    ).all()
    return {
        row.cas: {
            "name": row.preferred_name or row.cas,
            "zh": next(
                (name.text for name in row.names if name.lang == "zh" and name.is_preferred), None
            ),
        }
        for row in rows
    }


@router.get("/status", response_class=HTMLResponse, name="status_page")
def status_page(request: Request, session: SessionDep) -> HTMLResponse:
    stats = collect_stats(session)
    report = audit(session, limit=5)
    layers = coverage.collect(
        session, experimental_dir=Path(request.app.state.settings.experimental_dir)
    )
    described = next((layer for layer in layers.layers if layer.key == "descriptors"), None)
    return templates.TemplateResponse(
        request,
        "status.html",
        {
            "stats": {
                "molecules": stats.molecules,
                "cas_aliases": stats.cas_aliases,
                "descriptors": stats.descriptors,
                "concepts": stats.concepts,
                "receptors": stats.receptors,
                "receptor_activities": stats.receptor_activities,
                "sensor_points": stats.sensor_points,
                "described": described.molecules if described else 0,
                "described_ratio": layers.share(described.molecules if described else 0),
                "sources": [
                    {
                        "slug": source.slug,
                        "name": source.name,
                        "records": source.records,
                        "matched": source.matched,
                        "unmatched": source.unmatched,
                    }
                    for source in stats.sources
                ],
            },
            "layers": layers,
            "report": report,
            "description": (
                f"索引状态：{stats.molecules} 个分子、{stats.receptor_activities} 条受体证据、"
                "四项数据质量检查与来源覆盖。"
            ),
            "page_meta": _page_meta(request, "/status"),
        },
    )
