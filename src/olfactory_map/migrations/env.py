"""Alembic environment: migrations live inside the package so wheels carry them."""

from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine

from olfactory_map.config import get_settings
from olfactory_map.models import Base

config = context.config
target_metadata = Base.metadata

PLACEHOLDER_URL = "driver://user:pass@localhost/dbname"


def _database_url() -> str:
    """Prefer the URL injected by the caller, else the app settings."""
    injected = config.attributes.get("database_url")
    if injected:
        return str(injected)
    url = config.get_main_option("sqlalchemy.url") or ""
    return url if url and url != PLACEHOLDER_URL else get_settings().database_url


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
        # SQLite cannot ALTER a column, so autogenerate must copy tables instead.
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # The application passes its own connection so that in-memory SQLite (and any
    # caller-managed transaction) migrates the database it actually opened.
    connection = config.attributes.get("connection")
    if connection is not None:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            render_as_batch=True,
        )
        with context.begin_transaction():
            context.run_migrations()
        return

    engine = create_engine(_database_url(), future=True)
    with engine.connect() as opened:
        context.configure(
            connection=opened,
            target_metadata=target_metadata,
            compare_type=True,
            render_as_batch=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
