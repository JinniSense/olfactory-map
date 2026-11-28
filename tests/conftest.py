from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from olfactory_map.api.app import create_app
from olfactory_map.config import Settings
from olfactory_map.db import create_db_engine, create_session_factory, init_db, session_scope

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
