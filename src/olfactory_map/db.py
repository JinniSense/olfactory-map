"""Engine / session plumbing and schema migration entry points."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, inspect
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from .models import Base

MIGRATIONS_DIR = Path(__file__).parent / "migrations"

logger = logging.getLogger(__name__)


def create_db_engine(url: str) -> Engine:
    """Build an engine for ``url`` (SQLite for dev, Postgres for deployment)."""
    kwargs: dict[str, object] = {"future": True, "pool_pre_ping": True}
    if url.startswith("sqlite"):
        # FastAPI/TestClient hit SQLite from several threads.
        kwargs["connect_args"] = {"check_same_thread": False}
        if ":memory:" in url:
            kwargs["poolclass"] = StaticPool
    return create_engine(url, **kwargs)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def alembic_config(database_url: str) -> Config:
    """Alembic config pointed at the migrations shipped inside the package.

    The URL travels in ``config.attributes`` rather than an ini option: Windows
    paths render as ``C%3A/...`` and ConfigParser treats ``%`` as interpolation.
    """
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.attributes["database_url"] = database_url
    return config


def head_revision() -> str:
    """Latest revision in the shipped migration scripts."""
    return str(ScriptDirectory(str(MIGRATIONS_DIR)).get_current_head())


def current_revision(engine: Engine) -> str | None:
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def _run(engine: Engine, operation: str) -> None:
    """Run an Alembic command against this engine's own connection.

    Passing the connection (instead of a URL) keeps in-memory SQLite on the same
    database and lets the caller's engine own the transaction.
    """
    config = alembic_config(engine.url.render_as_string(hide_password=False))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        if operation == "upgrade":
            command.upgrade(config, "head")
        elif operation == "stamp":
            command.stamp(config, "head")
        else:  # pragma: no cover - guarded by the callers below
            raise ValueError(f"unknown migration operation: {operation}")


def init_db(engine: Engine) -> None:
    """Create any missing tables without touching Alembic state."""
    Base.metadata.create_all(engine)


def missing_tables(engine: Engine) -> set[str]:
    """Model tables absent from the database."""
    present = set(inspect(engine).get_table_names())
    return set(Base.metadata.tables) - present


def upgrade_schema(engine: Engine) -> None:
    """Apply pending migrations, recreating tables that went missing.

    ``alembic_version`` records what the migrations did, not what the database
    currently holds: if tables were dropped out of band (a manual ``drop_all``, a
    partial restore) Alembic still believes it is at head and would upgrade
    nothing, leaving every query broken. When the database is stamped but its
    tables are gone, recreate them first so ``db upgrade`` and startup self-heal.

    A table that a *pending* migration adds is not a missing table. Healing before
    the upgrade would create it, and the migration's own ``CREATE TABLE`` would
    then fail with "already exists", so healing only happens at head.
    """
    if "alembic_version" in inspect(engine).get_table_names():
        behind = current_revision(engine) != head_revision()
        missing = missing_tables(engine)
        if missing and not behind:
            logger.warning(
                "database is stamped as migrated but %d table(s) are missing (%s); recreating them",
                len(missing),
                ", ".join(sorted(missing)),
            )
            init_db(engine)
    _run(engine, "upgrade")
    # A pending migration can leave tables its own script never created (dropped
    # out of band before the upgrade), so repair once more afterwards.
    if "alembic_version" in inspect(engine).get_table_names():
        leftover = missing_tables(engine)
        if leftover:
            logger.warning(
                "migration left %d table(s) missing (%s); recreating them",
                len(leftover),
                ", ".join(sorted(leftover)),
            )
            init_db(engine)


def stamp_schema(engine: Engine) -> None:
    """Record the schema as up to date (adopting an existing database)."""
    _run(engine, "stamp")


def ensure_schema(engine: Engine) -> None:
    """Bring the database up to date, whichever state it is in.

    * empty database -> create the schema, then stamp it at head;
    * database created by an older release (no ``alembic_version``) -> adopt it by
      stamping head, so later releases can migrate it in place;
    * database already under Alembic control -> ``upgrade head``.
    """
    tables = set(inspect(engine).get_table_names())
    if "alembic_version" in tables:
        upgrade_schema(engine)
        return
    # Empty database, or one created by ``create_all`` before migrations existed.
    init_db(engine)
    stamp_schema(engine)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Transactional session: commit on success, roll back on error."""
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
