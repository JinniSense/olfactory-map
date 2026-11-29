from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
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

DATA_DIR = Path(__file__).parent / "data"


@pytest.fixture()
def data_dir() -> Path:
    return DATA_DIR


@pytest.fixture()
def engine() -> Iterator[Engine]:
    engine = create_db_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    yield engine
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
        database_url="sqlite+pysqlite:///:memory:",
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
