from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session, sessionmaker

from olfactory_map.api.app import create_app
from olfactory_map.config import Settings
from olfactory_map.db import (
    create_db_engine,
    create_session_factory,
    init_db,
    session_scope,
)
from olfactory_map.ingest.adapters import get_adapter
from olfactory_map.ingest.olfactionbase_pairs import RawReceptorPair
from olfactory_map.ingest.pipeline import Ingestor
from olfactory_map.models import Base

DATA_DIR = Path(__file__).parent / "data"

# Point this at the development database; the suite moves itself to a separate
# "<database>_test" database so a test run can never wipe the real index.
# e.g. postgresql+psycopg://olfactory:olfactory@127.0.0.1:5433/olfactory_map
_TEST_DATABASE_SUFFIX = "_test"
_RAW_POSTGRES_URL = os.environ.get("OLFACTORY_MAP_TEST_POSTGRES_URL", "").strip()


def isolate_database_url(url: str, suffix: str = _TEST_DATABASE_SUFFIX) -> str:
    """Return the throwaway database URL derived from ``url``.

    The suite drops and recreates every table, so it must never run against the
    database someone has their data in. A URL that already names a ``_test``
    database is left alone.
    """
    parsed = make_url(url)
    if not parsed.database or parsed.database.endswith(suffix):
        return url
    isolated = parsed.set(database=f"{parsed.database}{suffix}")
    # str(URL) masks the password as "***"; the suite has to be able to connect.
    return isolated.render_as_string(hide_password=False)


POSTGRES_TEST_URL = isolate_database_url(_RAW_POSTGRES_URL) if _RAW_POSTGRES_URL else ""


def _create_database_if_missing(url: URL) -> None:
    """Create the throwaway database, connecting to the maintenance database."""
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": url.database},
            ).scalar()
            if not exists:
                connection.execute(text(f'CREATE DATABASE "{url.database}"'))
    finally:
        admin.dispose()


@pytest.fixture()
def data_dir() -> Path:
    return DATA_DIR


@pytest.fixture(scope="session")
def prepare_database() -> None:
    """Bring the throwaway Postgres database into existence before it is opened."""
    if POSTGRES_TEST_URL:
        _create_database_if_missing(make_url(POSTGRES_TEST_URL))


@pytest.fixture(scope="session")
def backend_name() -> str:
    """Which backend the suite runs against: ``sqlite`` or ``postgresql``."""
    return "postgresql" if POSTGRES_TEST_URL else "sqlite"


@pytest.fixture(scope="session")
def suite_database_name() -> str:
    """Name of the database the suite runs in; empty for the in-memory SQLite run."""
    return make_url(POSTGRES_TEST_URL).database or "" if POSTGRES_TEST_URL else ""


@pytest.fixture(scope="session")
def isolate_url() -> Callable[[str], str]:
    """The URL-isolation rule, exposed so tests can pin it down."""
    return isolate_database_url


def _new_engine() -> Engine:
    return (
        create_db_engine(POSTGRES_TEST_URL)
        if POSTGRES_TEST_URL
        else create_db_engine("sqlite+pysqlite:///:memory:")
    )


def _reset(engine: Engine) -> None:
    """Remove every table, including Alembic's own version marker.

    ``drop_all`` only knows the model tables. Leaving a version row behind makes
    the database claim "stamped, but one revision behind" while its tables already
    have the new shape, and the next migration then fails on "already exists".
    """
    Base.metadata.drop_all(engine)
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE IF EXISTS alembic_version"))


@pytest.fixture()
def engine(prepare_database: None) -> Iterator[Engine]:
    """SQLite in memory by default, or a real Postgres when its URL is provided.

    Both paths build the schema from the models, so the same tests cover both
    backends; the Postgres run is what catches dialect-specific SQL.
    """
    engine = _new_engine()
    if POSTGRES_TEST_URL:
        _reset(engine)
    init_db(engine)
    yield engine
    if POSTGRES_TEST_URL:
        # Drop everything, then leave the database in a valid, empty state so a
        # following CLI run does not meet a schema that vanished under it.
        _reset(engine)
        init_db(engine)
    engine.dispose()


@pytest.fixture()
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(engine)


@pytest.fixture()
def session(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_scope(session_factory) as open_session:
        yield open_session


@pytest.fixture()
def client(engine: Engine) -> Iterator[TestClient]:
    settings = Settings(
        database_url=POSTGRES_TEST_URL or "sqlite+pysqlite:///:memory:",
        seed_vocab_on_startup=True,
    )
    app = create_app(settings=settings, engine=engine)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def seeded_client(client: TestClient, data_dir: Path) -> TestClient:
    """A client whose database holds a small, realistic cross-source index."""
    with session_scope(client.app.state.session_factory) as session:  # type: ignore[attr-defined]
        ingestor = Ingestor(session)
        for source, filename in (
            ("flavornet", "flavornet_sample.tsv"),
            ("tgsc", "tgsc_sample.csv"),
            ("zh_supplement", "zh_sample.csv"),
        ):
            ingestor.ingest(
                get_adapter(source).parse((data_dir / filename).read_text(encoding="utf-8"))
            )
        ingestor.ingest_sensor_points(
            get_adapter("sensor_csv").parse_sensor_points(
                (data_dir / "sensor_sample.csv").read_text(encoding="utf-8")
            )
        )
        ingestor.ingest_receptor_pairs(
            [RawReceptorPair(cas="121-33-5", receptor="OR1G1", organism="Human")]
        )
    return client
