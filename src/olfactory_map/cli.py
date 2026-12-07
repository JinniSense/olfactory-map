"""Command line interface: ``olfactory-map <command>``."""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from .config import get_settings
from .db import (
    create_db_engine,
    create_session_factory,
    current_revision,
    ensure_schema,
    head_revision,
    session_scope,
    upgrade_schema,
)
from .ingest.adapters import ADAPTERS, get_adapter
from .ingest.fema_profile import build_table as build_fema_table
from .ingest.fetch import fetch_flavornet
from .ingest.limits import build_table as build_threshold_table
from .ingest.olfactionbase_pairs import fetch_pairs
from .ingest.pdb import collect, dictionary_path, download_dictionary, write_ligands
from .ingest.pipeline import Ingestor, IngestStats
from .ingest.pubchem import PubChemClient, enrich_molecules, fill_from_csv, fill_missing_names
from .ingest.pubchem_odor import (
    HarvestStats,
    harvest,
    select_elements,
    summarize,
    write_csv,
)
from .ingest.resolutions import seed_resolutions
from .services.audit import AuditReport, NameConflict, audit
from .services.dataset import DATASET_NAME, build_dataset
from .services.dataset_import import import_dataset
from .services.industries import load as load_industries
from .services.industries import read_csv as read_industry_rows
from .services.merge import (
    MergeResult,
    merge_all_duplicates,
    merge_molecules,
    resolve_cas,
    split_alias,
)
from .services.portability import import_index, load_export, write_export
from .services.stats import collect_stats
from .services.vocabulary import (
    GapSuggestion,
    NearDuplicate,
    find_near_duplicate_terms,
    seed_vocabulary,
    suggest_gap_concepts,
)
from .services.zh_names import (
    find_name_collisions,
    find_shared_names,
    import_review_sheet,
    merge_reviewed_sheet,
    read_review_sheet,
    read_reviewed_cells,
    write_zh_name_sheet,
)


def _keep_returned_sheet(path: Path) -> Path | None:
    """Copy a sheet aside before regenerating it.

    The sheet on disk may hold proofreading the overlay has not captured yet; the
    reviewer re-saves it from a spreadsheet and would otherwise never know it was
    replaced. Cheap insurance, named so it is obvious where to look.
    """
    if not path.exists() or path.stat().st_size == 0:
        return None
    backup = path.with_name(f"{path.stem}-returned{path.suffix}")
    try:
        shutil.copyfile(path, backup)
    except OSError:
        return None
    return backup


def _write_target(path: Path, *, force: bool) -> Path:
    """Never overwrite a sheet the reviewer may still be editing.

    Regenerating straight into docs/zh-names.csv destroyed proofreading twice; the
    rule now is that an existing sheet is only replaced on request, and otherwise
    the fresh copy lands beside it with a name that says so.
    """
    if force or not path.exists():
        return path
    return path.with_name(f"{path.stem}.generated{path.suffix}")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="olfactory-map",
        description="嗅图 · Olfactory Map — 跨库气味索引与规范化层",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="create the schema and load seed data")

    db_cmd = sub.add_parser("db", help="inspect or upgrade the database schema")
    db_cmd.add_argument(
        "action", choices=["upgrade", "current", "head"], help="upgrade to head, or show revisions"
    )

    sub.add_parser("seed", help="load the bilingual descriptor vocabulary")

    ingest = sub.add_parser("ingest", help="ingest an upstream export")
    ingest.add_argument("source", choices=sorted(ADAPTERS), help="adapter slug")
    ingest.add_argument("file", type=Path, help="export file to read")
    ingest.add_argument("--encoding", default="utf-8-sig", help="file encoding (default utf-8-sig)")
    ingest.add_argument("--sensor", action="store_true", help="the file holds sensor measurements")
    ingest.add_argument(
        "--pairs", action="store_true", help="the file holds receptor–odorant pairs"
    )
    ingest.add_argument("--force", action="store_true", help="re-apply records already ingested")
    ingest.add_argument(
        "--no-resolve",
        action="store_true",
        help="ignore the human-adjudicated name resolution table",
    )

    sub.add_parser("fit", help="refit every sensor response curve")

    thresholds = sub.add_parser(
        "thresholds",
        help="harvest odour thresholds and occupational limits (HSDB annotations)",
    )
    thresholds.add_argument(
        "--out", type=Path, default=Path("data/thresholds.csv"), help="output CSV"
    )
    thresholds.add_argument(
        "--cache-dir", type=Path, default=Path("data/cache/pubchem-limits"), help="raw payloads"
    )
    thresholds.add_argument(
        "--refresh", action="store_true", help="ignore the cache and re-download both heading sets"
    )

    industries = sub.add_parser(
        "industries", help="load the industry → process step → molecule map"
    )
    industries.add_argument("file", type=Path, help="CSV such as data/industries.csv")

    fema = sub.add_parser(
        "fema-profiles",
        help="harvest FEMA flavour profiles for the molecules already indexed",
    )
    fema.add_argument("--out", type=Path, default=Path("data/fema-profiles.csv"), help="output CSV")
    fema.add_argument(
        "--cache-dir", type=Path, default=Path("data/cache/pubchem"), help="CID cache from enrich"
    )
    fema.add_argument("--max-pages", type=int, default=None, help="stop after N index pages")

    sub.add_parser("stats", help="print index coverage")

    fetch = sub.add_parser("fetch", help="download a source that has no export format")
    fetch.add_argument(
        "source",
        choices=["flavornet", "olfactionbase", "pubchem-odor"],
        help="source to download",
    )
    fetch.add_argument("--limit", type=int, default=None, help="stop after N odorants")
    fetch.add_argument("--max-pages", type=int, default=None, help="stop after N pair pages")
    fetch.add_argument("--delay", type=float, default=0.5, help="seconds between requests")
    fetch.add_argument(
        "--only",
        default=None,
        help="pubchem-odor: keep only compounds containing these elements (e.g. I,Se)",
    )
    fetch.add_argument(
        "--out", type=Path, default=None, help="output file (a default per source is used)"
    )

    enrich = sub.add_parser("enrich", help="fill molecule properties from PubChem by CAS")
    enrich.add_argument("--limit", type=int, default=None, help="only the first N molecules")
    enrich.add_argument("--cas", nargs="*", default=None, help="specific CAS numbers")
    enrich.add_argument("--delay", type=float, default=0.25, help="seconds between requests")
    enrich.add_argument(
        "--from",
        dest="from_csv",
        type=Path,
        default=None,
        help="read formula/SMILES/InChIKey from a harvested CSV instead of PubChem",
    )
    enrich.add_argument("--cache-dir", type=Path, default=Path("data/cache/pubchem"))
    enrich.add_argument(
        "--refresh",
        action="store_true",
        help="ignore the cache and re-resolve every molecule (fixes stale CIDs)",
    )
    enrich.add_argument(
        "--names",
        action="store_true",
        help="also record PubChem's name for molecules upstream left as a bare CAS",
    )

    audit_cmd = sub.add_parser("audit", help="report alignment and vocabulary gaps")
    audit_cmd.add_argument("--limit", type=int, default=20, help="rows per section")

    structures = sub.add_parser(
        "pdb-structures", help="fetch measured ligand coordinates (PDB) for the index"
    )
    structures.add_argument("--cas", nargs="*", default=None, help="specific CAS numbers")
    structures.add_argument("--out", type=Path, default=Path("data/experimental"))
    structures.add_argument("--cache-dir", type=Path, default=Path("data/cache/pdb"))
    structures.add_argument(
        "--download-dictionary",
        action="store_true",
        help="fetch the ~120 MB PDB ligand dictionary first (needed once)",
    )

    conflicts = sub.add_parser(
        "conflicts", help="list ambiguous names and emit an adjudication stub"
    )
    conflicts.add_argument("--limit", type=int, default=50, help="max conflicts to list")
    conflicts.add_argument(
        "--write", type=Path, default=None, help="append a CSV stub for human review"
    )

    suggest = sub.add_parser(
        "vocab-suggest", help="propose concepts for unclassified descriptor terms"
    )
    suggest.add_argument("--threshold", type=float, default=0.7, help="minimum similarity")
    suggest.add_argument("--top", type=int, default=3, help="candidates per term")
    suggest.add_argument(
        "--duplicates",
        action="store_true",
        help="also list near-identical terms that sit in different concepts",
    )
    suggest.add_argument("--limit", type=int, default=30, help="max rows per section")

    zh_names = sub.add_parser(
        "zh-names", help="write a review sheet of proposed Chinese molecule names"
    )
    zh_names.add_argument(
        "--out",
        type=Path,
        default=Path("docs/zh-names.csv"),
        help="output CSV (open it in a spreadsheet and proofread the suggested_zh column)",
    )
    zh_names.add_argument(
        "--reviewed",
        type=Path,
        default=Path("docs/zh-names-reviewed.csv"),
        help="cells a reviewer already settled; they win over the proposals (skipped if absent)",
    )
    zh_names.add_argument(
        "--force",
        action="store_true",
        help="overwrite an existing sheet (default: write <name>.generated.csv instead)",
    )

    zh_import = sub.add_parser(
        "zh-names-import", help="load a proofread Chinese-name sheet into molecule_names"
    )
    zh_import.add_argument("file", type=Path, help="the sheet you returned, edited")
    zh_import.add_argument(
        "--dry-run", action="store_true", help="report what would change without writing"
    )

    zh_merge = sub.add_parser(
        "zh-names-merge",
        help="fold the cells a reviewer changed into zh-names-reviewed.csv, then regenerate",
    )
    zh_merge.add_argument("file", type=Path, help="the sheet the reviewer returned")
    zh_merge.add_argument(
        "--baseline",
        default="HEAD:docs/zh-names.csv",
        help=(
            "the sheet they started from; a path, or a git revision like "
            "HEAD:docs/zh-names.csv (the file on disk is already their edited copy)"
        ),
    )
    zh_merge.add_argument(
        "--reviewed",
        type=Path,
        default=Path("docs/zh-names-reviewed.csv"),
        help="overlay to update",
    )
    zh_merge.add_argument(
        "--out",
        type=Path,
        default=Path("docs/zh-names.csv"),
        help="sheet to regenerate once the overlay is updated",
    )

    export_cmd = sub.add_parser("export", help="write the whole index to a JSON dump")
    export_cmd.add_argument(
        "--out", type=Path, default=Path("data/export/olfactory-map.json"), help="output path"
    )

    import_cmd = sub.add_parser("import", help="load a JSON dump into the database")
    import_cmd.add_argument("file", type=Path, help="dump produced by 'export'")

    dataset_cmd = sub.add_parser(
        "dataset", help="write the citable data package (CSV tables + manifest + CITATION.cff)"
    )
    dataset_cmd.add_argument(
        "--out",
        type=Path,
        default=Path("dist"),
        help="directory to write into; a versioned folder is created inside it",
    )
    dataset_cmd.add_argument(
        "--version", default=None, help="dataset version (default: the package version)"
    )
    dataset_cmd.add_argument(
        "--author", default="The olfactory-map authors", help="name that goes in CITATION.cff"
    )

    dataset_import = sub.add_parser(
        "dataset-import",
        help="rebuild the database from a data package (the CSVs written by 'dataset')",
    )
    dataset_import.add_argument("folder", type=Path, help="package directory to read")

    static_cmd = sub.add_parser(
        "build-static", help="render the whole site to files for GitHub Pages"
    )
    static_cmd.add_argument(
        "--out", type=Path, default=Path("site"), help="directory to write the site into"
    )
    static_cmd.add_argument(
        "--site-url",
        default="",
        help="public address the site will live at, used in the 纠错 issue text "
        "(e.g. https://jinnisense.github.io/olfactory-map)",
    )
    static_cmd.add_argument(
        "--branch",
        default="",
        help="also commit the built files onto this local branch (e.g. gh-pages); "
        "pushing it is then the only step left",
    )
    static_cmd.add_argument(
        "--push",
        action="store_true",
        help="with --branch: push the commit to origin right away (uses your git credentials)",
    )

    merge = sub.add_parser("merge", help="fold molecules that share an InChIKey into one record")
    merge.add_argument("--dry-run", action="store_true", help="show what would be merged")
    merge.add_argument(
        "--keep", default=None, help="keep this CAS as the surviving record (single pair)"
    )
    merge.add_argument("--drop", nargs="+", default=None, help="CAS numbers to merge into --keep")

    unmerge = sub.add_parser("unmerge", help="undo a merge: give an alias CAS its own record")
    unmerge.add_argument("cas", help="the alias CAS to split back out")
    unmerge.add_argument(
        "--keep-structure",
        action="store_true",
        help="copy the surviving record's structure (only if it is verified for this CAS)",
    )

    serve = sub.add_parser("serve", help="run the HTTP API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true", help="reload on code changes (development)")
    return parser


def _format_stats(stats: IngestStats) -> str:
    fields = stats.as_dict()
    return f"[{fields['source']}] " + " ".join(
        f"{key}={value}" for key, value in fields.items() if key != "source"
    )


def _describe_conflict(conflict: NameConflict) -> str:
    parts = []
    for entry in conflict.entries:
        sources = "/".join(entry.sources) if entry.sources else "no source"
        parts.append(f"{entry.cas} ({sources})")
    tag = "  [same substance, duplicate CAS]" if conflict.is_duplicate_registration else ""
    return f"{conflict.name!r} -> {', '.join(parts)}{tag}"


def _conflict_stub(conflicts: list[NameConflict]) -> str:
    """CSV rows a human can fill in: raw_name,source_db,cas_number,preferred_name.

    Duplicate registrations are skipped: they need a merge decision, not a rename.
    """
    lines = ["raw_name,source_db,cas_number,preferred_name"]
    for conflict in conflicts:
        if conflict.is_duplicate_registration:
            continue
        for entry in conflict.entries:
            sources = entry.sources or ("",)
            for source in sources:
                lines.append(f"{conflict.name},{source},{entry.cas},")
    return "\n".join(lines) + "\n"


def _format_merge(results: list[MergeResult], *, dry_run: bool) -> str:
    if not results:
        return "no duplicate registrations found"
    prefix = "would merge" if dry_run else "merged"
    lines = []
    for result in results:
        if not result.merged_cas:
            continue
        lines.append(
            f"{prefix} {', '.join(result.merged_cas)} -> {result.primary_cas} "
            f"(records +{result.records_moved}, descriptors +{result.descriptors_moved}"
            f"/-{result.descriptors_dropped}, names +{result.names_moved}"
            f"/-{result.names_dropped})"
        )
    return "\n".join(lines) or "no duplicate registrations found"


def _format_suggestions(suggestions: Sequence[GapSuggestion], *, limit: int) -> str:
    if not suggestions:
        return "no unclassified descriptor terms"
    lines = [f"unclassified terms: {len(suggestions)}"]
    for item in suggestions[:limit]:
        candidates = " | ".join(
            f"{candidate.concept_slug} {candidate.score:.2f} ({candidate.matched_term})"
            for candidate in item.candidates
        )
        lines.append(f"  [{item.lang}] {item.term!r} molecules={item.molecules} -> {candidates}")
    if len(suggestions) > limit:
        lines.append(f"  … {len(suggestions) - limit} more")
    lines.append("nothing is applied automatically: add the term to the concept in")
    lines.append("src/olfactory_map/data/vocab_zh_en.json, then run 'seed'.")
    return "\n".join(lines)


def _format_near_duplicates(duplicates: Sequence[NearDuplicate], *, limit: int) -> str:
    if not duplicates:
        return "no near-duplicate terms across concepts"
    lines = [f"near-duplicate terms across concepts: {len(duplicates)}"]
    for item in duplicates[:limit]:
        lines.append(
            f"  [{item.lang}] {item.term!r} ({item.concept_slug}) "
            f"≈ {item.other_term!r} ({item.other_concept_slug}) {item.score:.2f}"
        )
    if len(duplicates) > limit:
        lines.append(f"  … {len(duplicates) - limit} more")
    return "\n".join(lines)


def _format_audit(report: AuditReport) -> str:
    coverage = report.coverage
    lines = [
        f"coverage: molecules={coverage.total} formula={coverage.formula} "
        f"smiles={coverage.smiles} inchi_key={coverage.inchi_key} "
        f"iupac_name={coverage.iupac_name} "
        f"complete={coverage.complete} ({coverage.complete_ratio:.0%})",
        _section_header("unmatched records", len(report.unmatched), report.unmatched_total),
    ]
    for record in report.unmatched:
        lines.append(
            f"  [{record.source}] {record.external_id} name={record.name!r} cas={record.raw_cas!r}"
        )
    lines.append(
        _section_header("name conflicts", len(report.name_conflicts), report.name_conflict_total)
    )
    for conflict in report.name_conflicts:
        lines.append("  " + _describe_conflict(conflict))
    lines.append(
        _section_header(
            "descriptors without a concept",
            len(report.descriptor_gaps),
            report.descriptor_gap_total,
        )
    )
    for gap in report.descriptor_gaps:
        lines.append(f"  ({gap.lang}) {gap.text!r} used by {gap.molecules} molecule(s)")
    lines.append(f"duplicate registrations: {len(report.duplicate_registrations)}")
    for group in report.duplicate_registrations:
        lines.append(f"  {group.inchi_key}: {', '.join(group.cas_numbers)}")
    return "\n".join(lines)


def _section_header(label: str, shown: int, total: int) -> str:
    suffix = f" (showing {shown} of {total})" if total > shown else ""
    return f"{label}: {total}{suffix}"


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    settings = get_settings()

    if args.command == "serve":
        import uvicorn

        uvicorn.run(
            "olfactory_map.api.app:create_app",
            factory=True,
            host=args.host,
            port=args.port,
            reload=args.reload,
        )
        return 0

    if args.command == "fetch":
        if args.source == "pubchem-odor":
            print("harvesting PubChem odour annotations (HSDB) ...", flush=True)
            harvest_stats = HarvestStats()
            everything = harvest(max_pages=args.max_pages, stats=harvest_stats)
            chosen = select_elements(everything, args.only.split(",")) if args.only else everything
            out = args.out or Path("data/odor-candidates.csv")
            write_csv(out, chosen)
            print(
                f"pubchem-odor: annotations={harvest_stats.annotations} "
                f"compounds={harvest_stats.compounds} odorless={harvest_stats.odorless} "
                f"salts={harvest_stats.multi_component} "
                f"unparsable={harvest_stats.unparsable} "
                f"no_cas={harvest_stats.no_cas} "
                f"cas_by_name={harvest_stats.cas_by_name}"
            )
            print(
                f"candidates={len(everything)} with_words={harvest_stats.with_descriptors} "
                f"selected={len(chosen)} -> {out}"
            )
            print("elements in selection: " + (summarize(chosen) or "none"))
            return 0

        if args.source == "flavornet":
            print("downloading flavornet pages ...", flush=True)
            tsv, result = fetch_flavornet(limit=args.limit, delay=args.delay)
            out = args.out or Path("data/raw/flavornet.tsv")
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(tsv, encoding="utf-8")
            print(
                f"flavornet: rows={result.rows} detail_pages={result.detail_pages} "
                f"failed={len(result.failed)} -> {out}"
            )
            if result.failed:
                print("failed CAS: " + ", ".join(result.failed))
            return 0

        print("downloading olfactionbase OR-odorant pairs ...", flush=True)
        csv_text, pairs_result = fetch_pairs(max_pages=args.max_pages, delay=args.delay)
        out = args.out or Path("data/raw/olfactionbase_pairs.csv")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(csv_text, encoding="utf-8")
        print(
            f"olfactionbase: pairs={pairs_result.rows} pages={pairs_result.pages} "
            f"failed_pages={pairs_result.failed_pages} -> {out}"
        )
        return 0

    engine = create_db_engine(settings.database_url)
    if args.command == "db":
        if args.action == "head":
            print(f"head revision: {head_revision()}")
            return 0
        if args.action == "current":
            print(f"database: {settings.database_url}")
            print(f"current revision: {current_revision(engine) or 'none'}")
            return 0
        upgrade_schema(engine)
        print(f"database upgraded to {current_revision(engine) or 'none'}")
        return 0

    ensure_schema(engine)
    session_factory = create_session_factory(engine)

    if args.command == "build-static":
        from .api.app import create_app
        from .web.static_site import build_static_site, publish_commit, push_commit

        if args.site_url:
            settings = settings.model_copy(update={"site_url": args.site_url})
        app = create_app(settings=settings, engine=engine)
        with session_scope(app.state.session_factory) as session:
            site = build_static_site(app, session, args.out)
        print(f"wrote {site.describe()}")
        if args.branch:
            commit, command = publish_commit(args.out, args.branch)
            print(f"staged for {args.branch} as commit {commit[:7]}")
            if args.push:
                print(push_commit(commit, args.branch, repo=args.out.resolve()))
            else:
                print(f"publish with: {command}")
        return 0

    with session_scope(session_factory) as session:
        if args.command == "init-db":
            seeded = seed_vocabulary(session)
            resolutions = seed_resolutions(session)
            print(
                f"database ready: {settings.database_url} "
                f"(vocabulary: concepts +{seeded.concepts_created}, "
                f"descriptors +{seeded.descriptors_created}; "
                f"name resolutions: +{resolutions.created})"
            )
        elif args.command == "seed":
            seeded = seed_vocabulary(session)
            resolutions = seed_resolutions(session)
            print(
                f"vocabulary: concepts +{seeded.concepts_created}, "
                f"descriptors +{seeded.descriptors_created} -{seeded.descriptors_removed}; "
                f"name resolutions: +{resolutions.created}, ~{resolutions.updated}"
            )
        elif args.command == "ingest":
            adapter = get_adapter(args.source)
            text = Path(args.file).read_text(encoding=args.encoding)
            ingestor = Ingestor(session, resolve_names=not args.no_resolve)
            if args.sensor:
                print(
                    _format_stats(ingestor.ingest_sensor_points(adapter.parse_sensor_points(text)))
                )
            elif args.pairs:
                print(_format_stats(ingestor.ingest_receptor_pairs(adapter.parse_pairs(text))))
            else:
                print(_format_stats(ingestor.ingest(adapter.parse(text), force=args.force)))
        elif args.command == "fit":
            fitted = Ingestor(session).refit_curves()
            print(f"sensor curves fitted: {fitted}")
        elif args.command == "thresholds":
            counts = build_threshold_table(
                session,
                args.out,
                cache_dir=args.cache_dir,
                refresh=args.refresh,
            )
            print(
                f"thresholds: annotations={counts['annotations']} rows={counts['rows']} "
                f"odour={counts['odour']} tlv={counts['tlv']} paired={counts['paired']} "
                f"-> {args.out}"
            )
        elif args.command == "fema-profiles":
            fema_counts = build_fema_table(
                session, args.out, cache_dir=args.cache_dir, max_pages=args.max_pages
            )
            print(
                f"fema-profiles: profiles={fema_counts['profiles']} "
                f"not_in_index={fema_counts['not_in_index']} "
                f"no_words={fema_counts['no_words']} rows={fema_counts['rows']} "
                f"terms={fema_counts['terms']} -> {args.out}"
            )
        elif args.command == "industries":
            rows = read_industry_rows(args.file)
            mapped = load_industries(session, rows)
            session.commit()
            print(
                f"industries: rows={mapped.rows} industries={mapped.industries} "
                f"links_created={mapped.links_created} links_updated={mapped.links_updated} "
                f"missing={len(mapped.missing_molecules)}"
            )
            if mapped.missing_molecules:
                print(
                    "not in the index (add the molecule first): "
                    + ", ".join(sorted(set(mapped.missing_molecules)))
                )
        elif args.command == "enrich":
            if args.from_csv is not None:
                filled = fill_from_csv(session, args.from_csv)
                session.commit()
                print(
                    f"from {args.from_csv}: sourced={filled.enriched} "
                    f"already_complete={filled.already_complete} "
                    f"not_in_file={filled.not_found}"
                )
            else:
                client = PubChemClient(args.cache_dir, delay=args.delay)
                stats = enrich_molecules(
                    session,
                    client,
                    cas_numbers=args.cas,
                    limit=args.limit,
                    refresh=args.refresh,
                )
                print(
                    f"pubchem: requested={stats.requested} enriched={stats.enriched} "
                    f"already_complete={stats.already_complete} "
                    f"not_found={stats.not_found} failed={stats.failed}"
                )
                if args.names:
                    named = fill_missing_names(session, client, cas_numbers=args.cas)
                    print(
                        f"names: requested={named.requested} named={named.named} "
                        f"not_found={named.not_found} failed={named.failed}"
                    )
        elif args.command == "export":
            count = write_export(session, args.out)
            print(f"exported {count} molecules -> {args.out}")
        elif args.command == "import":
            payload = load_export(args.file)
            imported = import_index(session, payload)
            summary = " ".join(
                f"{key}={value}" for key, value in imported.as_dict().items() if value
            )
            print(f"imported {summary}" if summary else "nothing imported (already up to date)")
        elif args.command == "dataset":
            manifest = build_dataset(
                session,
                args.out / f"{DATASET_NAME}-{args.version or __version__}",
                version=args.version,
                author=args.author,
            )
            print(f"wrote {manifest.describe()}")
        elif args.command == "dataset-import":
            loaded = import_dataset(session, args.folder)
            print(f"imported {loaded.describe()}")
        elif args.command == "audit":
            print(_format_audit(audit(session, limit=args.limit)))
        elif args.command == "pdb-structures":
            if args.download_dictionary or not dictionary_path(args.cache_dir).exists():
                print(f"downloading the ligand dictionary to {args.cache_dir} …")
                download_dictionary(args.cache_dir)
            ligands, ligand_stats = collect(session, args.cache_dir, cas_numbers=args.cas)
            written = write_ligands(ligands, args.out)
            print(f"pdb ligands: {ligand_stats.describe()}")
            print(f"wrote {written} measured conformations -> {args.out}")
        elif args.command == "vocab-suggest":
            print(
                _format_suggestions(
                    suggest_gap_concepts(session, threshold=args.threshold, per_term=args.top),
                    limit=args.limit,
                )
            )
            if args.duplicates:
                print(_format_near_duplicates(find_near_duplicate_terms(session), limit=args.limit))
        elif args.command == "zh-names":
            target = _write_target(args.out, force=args.force)
            if target != args.out:
                print(f"{args.out} already exists; writing a fresh copy beside it instead")
            kept = _keep_returned_sheet(target)
            sheet = write_zh_name_sheet(session, target, reviewed=args.reviewed)
            if kept is not None:
                print(f"kept the previous copy at {kept}")
            print(f"wrote {target}: {sheet.describe()}")
            # The same cells the sheet was written from, so the checks below describe
            # the file just written rather than the raw proposals.
            decided = read_reviewed_cells(args.reviewed) if args.reviewed else {}
            collisions = find_name_collisions(session, decided)
            for name, entries in sorted(collisions.items())[:10]:
                joined = ", ".join(f"{cas} ({formula})" for cas, formula in entries)
                print(f"  collision: {name} -> {joined}")
            shared = find_shared_names(session, decided)
            for name, carriers in sorted(shared.items()):
                if name in collisions:
                    continue
                joined = ", ".join(f"{cas} ({formula}) {role}" for cas, formula, role in carriers)
                print(f"  shared alias: {name} -> {joined}")
            print("proofread the suggested_zh column; nothing is applied automatically")
        elif args.command == "zh-names-import":
            reviewed = import_review_sheet(
                session, read_review_sheet(args.file), dry_run=args.dry_run
            )
            prefix = "dry run: " if args.dry_run else ""
            print(
                f"{prefix}rows={reviewed.rows} imported={reviewed.imported} "
                f"updated={reviewed.updated} unchanged={reviewed.unchanged} "
                f"blank={reviewed.blank} aliases={reviewed.aliases_added} "
                f"aliases_removed={reviewed.aliases_removed} "
                f"unknown_cas={reviewed.unknown_cas} duplicates={reviewed.duplicates}"
            )
        elif args.command == "zh-names-merge":
            merged = merge_reviewed_sheet(args.file, args.baseline, args.reviewed)
            print(
                f"overlay rows={merged.rows} cells_taken={merged.changed} "
                f"cells_cleared={merged.cleared} unknown_cas={merged.unknown_cas}"
            )
            kept = _keep_returned_sheet(args.out)
            sheet = write_zh_name_sheet(session, args.out, reviewed=args.reviewed)
            if kept is not None:
                print(f"kept the previous copy at {kept}")
            print(f"wrote {args.out}: {sheet.describe()}")
        elif args.command == "conflicts":
            report = audit(session, limit=args.limit)
            conflicts = report.name_conflicts
            if not conflicts:
                print("no name conflicts")
            duplicates = [c for c in conflicts if c.is_duplicate_registration]
            for conflict in conflicts:
                print(_describe_conflict(conflict))
            if report.name_conflict_total > len(conflicts):
                print(
                    f"(showing {len(conflicts)} of {report.name_conflict_total} conflicts; "
                    "raise --limit to see more)"
                )
            if duplicates:
                print(
                    f"{len(duplicates)} conflict(s) are the same substance under several "
                    "CAS numbers; merging those needs a separate decision"
                )
            if args.write is not None and conflicts:
                stub = _conflict_stub(conflicts)
                args.write.parent.mkdir(parents=True, exist_ok=True)
                args.write.write_text(stub, encoding="utf-8")
                print(f"adjudication stub written to {args.write} (fill in preferred_name)")
        elif args.command == "merge":
            if args.keep and args.drop:
                primary = resolve_cas(session, args.keep)
                if primary is None:
                    print(f"unknown CAS: {args.keep}")
                    return 1
                merge_targets = []
                for cas in args.drop:
                    duplicate = resolve_cas(session, cas)
                    if duplicate is None:
                        print(f"unknown CAS: {cas}")
                        return 1
                    merge_targets.append(duplicate)
                if args.dry_run:
                    print(
                        _format_merge(
                            [MergeResult(primary_cas=primary.cas, merged_cas=list(args.drop))],
                            dry_run=True,
                        )
                    )
                else:
                    print(
                        _format_merge(
                            [merge_molecules(session, primary, merge_targets)], dry_run=False
                        )
                    )
            elif args.keep or args.drop:
                print("use --keep and --drop together, or neither for every duplicate group")
                return 1
            else:
                print(
                    _format_merge(
                        merge_all_duplicates(session, dry_run=args.dry_run), dry_run=args.dry_run
                    )
                )
        elif args.command == "unmerge":
            try:
                restored = split_alias(session, args.cas, keep_structure=args.keep_structure)
            except ValueError as exc:
                print(exc)
                return 1
            structure = "with copied structure" if args.keep_structure else "without structure"
            print(f"{restored.cas} split back out as its own molecule ({structure})")
        elif args.command == "stats":
            snapshot = collect_stats(session)
            print(
                f"molecules={snapshot.molecules} cas_aliases={snapshot.cas_aliases} "
                f"source_records={snapshot.source_records} "
                f"unmatched={snapshot.unmatched_records} "
                f"multi_source={snapshot.multi_source_molecules} "
                f"descriptors={snapshot.descriptors} concepts={snapshot.concepts} "
                f"sensors={snapshot.sensors} points={snapshot.sensor_points} "
                f"curves={snapshot.sensor_curves} "
                f"receptors={snapshot.receptors} activities={snapshot.receptor_activities}"
            )
            for source in snapshot.sources:
                print(
                    f"  {source.slug:<16} records={source.records:<6} "
                    f"matched={source.matched:<6} unmatched={source.unmatched}"
                )

    return 0


if __name__ == "__main__":
    sys.exit(main())
