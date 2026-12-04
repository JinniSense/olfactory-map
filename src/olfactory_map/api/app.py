"""FastAPI application factory."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine

from .. import __version__
from ..config import Settings, get_settings
from ..db import create_db_engine, create_session_factory, ensure_schema, session_scope
from ..ingest.resolutions import seed_resolutions
from ..services.vocabulary import seed_vocabulary
from ..web.routes import STATIC_DIR
from ..web.routes import router as web_router
from .routes import api_router

DESCRIPTION = """
嗅图 · Olfactory Map 是跨库气味索引与规范化层。

它不重复收录分子：用 CAS 号把 TGSC、Flavornet、OlfactionBase 等上游记录对齐到同一分子，
再补上中英描述词表与传感器响应曲线，形成「分子—受体—传感器—中英描述」四元可查索引。
"""


def create_app(settings: Settings | None = None, engine: Engine | None = None) -> FastAPI:
    """Build the ASGI app.

    Passing ``engine`` lets tests (or an operator) reuse an existing database
    instead of the one configured through ``OLFACTORY_MAP_DATABASE_URL``.
    """
    settings = settings or get_settings()
    engine = engine or create_db_engine(settings.database_url)
    ensure_schema(engine)
    session_factory = create_session_factory(engine)

    if settings.seed_vocab_on_startup:
        with session_scope(session_factory) as session:
            seed_vocabulary(session)
            seed_resolutions(session)

    app = FastAPI(
        title="嗅图 · Olfactory Map",
        version=__version__,
        description=DESCRIPTION,
        # FastAPI 0.165 turns its OpenTelemetry middleware on whenever it believes a
        # provider is configured, and 0.165.1 calls opentelemetry's get_logger with
        # arguments 1.46 made keyword-only -- so every request raised TypeError.
        # This app exports no telemetry, so switch the middleware off rather than
        # pinning a transitive dependency we do not use.
        telemetry={"tracing": False, "metrics": False, "logs": False},
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory

    @app.get("/health", tags=["meta"], summary="Liveness probe")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    app.include_router(api_router, prefix=settings.api_prefix)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.include_router(web_router)
    return app
