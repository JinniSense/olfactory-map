"""Command line interface: ``olfactory-map <command>``."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from .config import get_settings
from .db import create_db_engine, create_session_factory, init_db, session_scope
from .ingest.adapters import ADAPTERS, get_adapter
from .ingest.pipeline import Ingestor, IngestStats
from .services.stats import collect_stats
from .services.vocabulary import seed_vocabulary


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="olfactory-map",
        description="嗅图 · Olfactory Map — 跨库气味索引与规范化层",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="create missing tables")

    sub.add_parser("seed", help="load the bilingual descriptor vocabulary")

    ingest = sub.add_parser("ingest", help="ingest an upstream export")
    ingest.add_argument("source", choices=sorted(ADAPTERS), help="adapter slug")
    ingest.add_argument("file", type=Path, help="export file to read")
    ingest.add_argument("--encoding", default="utf-8-sig", help="file encoding (default utf-8-sig)")
    ingest.add_argument("--sensor", action="store_true", help="the file holds sensor measurements")
    ingest.add_argument("--force", action="store_true", help="re-apply records already ingested")

    sub.add_parser("fit", help="refit every sensor response curve")

    sub.add_parser("stats", help="print index coverage")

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

    engine = create_db_engine(settings.database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    with session_scope(session_factory) as session:
        if args.command == "init-db":
            seeded = seed_vocabulary(session)
            print(
                f"database ready: {settings.database_url} "
                f"(vocabulary: concepts +{seeded.concepts_created}, "
                f"descriptors +{seeded.descriptors_created})"
            )
        elif args.command == "seed":
            seeded = seed_vocabulary(session)
            print(
                f"vocabulary: concepts +{seeded.concepts_created}, "
                f"descriptors +{seeded.descriptors_created}"
            )
        elif args.command == "ingest":
            adapter = get_adapter(args.source)
            text = Path(args.file).read_text(encoding=args.encoding)
            ingestor = Ingestor(session)
            if args.sensor:
                print(
                    _format_stats(ingestor.ingest_sensor_points(adapter.parse_sensor_points(text)))
                )
            else:
                print(_format_stats(ingestor.ingest(adapter.parse(text), force=args.force)))
        elif args.command == "fit":
            fitted = Ingestor(session).refit_curves()
            print(f"sensor curves fitted: {fitted}")
        elif args.command == "stats":
            snapshot = collect_stats(session)
            print(
                f"molecules={snapshot.molecules} source_records={snapshot.source_records} "
                f"unmatched={snapshot.unmatched_records} "
                f"multi_source={snapshot.multi_source_molecules} "
                f"descriptors={snapshot.descriptors} concepts={snapshot.concepts} "
                f"sensors={snapshot.sensors} points={snapshot.sensor_points} "
                f"curves={snapshot.sensor_curves}"
            )
            for source in snapshot.sources:
                print(
                    f"  {source.slug:<16} records={source.records:<6} "
                    f"matched={source.matched:<6} unmatched={source.unmatched}"
                )

    return 0


if __name__ == "__main__":
    sys.exit(main())
