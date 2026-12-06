from __future__ import annotations

from pathlib import Path

from alembic import command
from sqlalchemy import Engine, inspect, text

from olfactory_map.db import (
    alembic_config,
    create_db_engine,
    current_revision,
    ensure_schema,
    head_revision,
    init_db,
    upgrade_schema,
)


def _tables(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names())


def test_head_revision_exists() -> None:
    assert head_revision()


def test_upgrade_builds_the_full_schema(tmp_path: Path) -> None:
    engine = create_db_engine(f"sqlite+pysqlite:///{(tmp_path / 'up.db').as_posix()}")

    upgrade_schema(engine)

    tables = _tables(engine)
    assert "alembic_version" in tables
    assert {
        "molecules",
        "molecule_cas_aliases",
        "sources",
        "source_records",
        "descriptor_concepts",
        "descriptors",
        "molecule_descriptors",
        "name_resolutions",
        "receptors",
        "receptor_activities",
        "sensors",
        "sensor_response_points",
        "sensor_response_curves",
        "industries",
        "molecule_industries",
    } <= tables
    assert current_revision(engine) == head_revision()
    engine.dispose()


def test_upgrade_is_idempotent(tmp_path: Path) -> None:
    engine = create_db_engine(f"sqlite+pysqlite:///{(tmp_path / 'twice.db').as_posix()}")

    upgrade_schema(engine)
    upgrade_schema(engine)

    assert current_revision(engine) == head_revision()
    engine.dispose()


def test_ensure_schema_creates_and_stamps_an_empty_database(tmp_path: Path) -> None:
    engine = create_db_engine(f"sqlite+pysqlite:///{(tmp_path / 'empty.db').as_posix()}")

    ensure_schema(engine)

    assert current_revision(engine) == head_revision()
    assert "molecules" in _tables(engine)
    engine.dispose()


def test_ensure_schema_adopts_a_database_built_by_create_all(tmp_path: Path) -> None:
    """Databases from releases without Alembic must upgrade in place, not be recreated."""
    url = f"sqlite+pysqlite:///{(tmp_path / 'legacy.db').as_posix()}"
    engine = create_db_engine(url)
    init_db(engine)
    assert "alembic_version" not in _tables(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO molecules (cas, preferred_name, created_at, updated_at) "
                "VALUES ('121-33-5', 'vanillin', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )

    ensure_schema(engine)

    assert current_revision(engine) == head_revision()
    with engine.connect() as connection:
        kept = connection.execute(text("SELECT cas FROM molecules")).scalars().all()
    assert kept == ["121-33-5"]
    engine.dispose()


def test_upgrade_recreates_tables_that_vanished(tmp_path: Path) -> None:
    """Alembic records history, not reality: dropped tables must be restored."""
    url = f"sqlite+pysqlite:///{(tmp_path / 'half.db').as_posix()}"
    engine = create_db_engine(url)
    upgrade_schema(engine)
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE molecule_cas_aliases"))
    assert "molecule_cas_aliases" not in _tables(engine)

    upgrade_schema(engine)

    assert "molecule_cas_aliases" in _tables(engine)
    assert current_revision(engine) == head_revision()
    engine.dispose()


def test_ensure_schema_is_a_no_op_on_a_migrated_database(tmp_path: Path) -> None:
    """Re-running startup on an up-to-date database must keep the data."""
    url = f"sqlite+pysqlite:///{(tmp_path / 'current.db').as_posix()}"
    engine = create_db_engine(url)
    upgrade_schema(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO molecules (cas, preferred_name, created_at, updated_at) "
                "VALUES ('64-17-5', 'ethanol', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )

    ensure_schema(engine)

    assert current_revision(engine) == head_revision()
    with engine.connect() as connection:
        assert connection.execute(text("SELECT cas FROM molecules")).scalars().all() == ["64-17-5"]
    engine.dispose()


def test_a_pending_migration_that_adds_a_table_is_not_a_missing_table(tmp_path: Path) -> None:
    """Self-healing must not pre-create what the next migration creates.

    The previous release's schema lacked ``molecule_names``; creating it first and
    then running the migration fails with "table already exists".
    """
    url = f"sqlite+pysqlite:///{(tmp_path / 'pending.db').as_posix()}"
    engine = create_db_engine(url)
    init_db(engine)
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE molecule_names"))
        connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        connection.execute(text("INSERT INTO alembic_version VALUES ('14159f07ae8b')"))
    assert "molecule_names" not in _tables(engine)

    upgrade_schema(engine)

    assert "molecule_names" in _tables(engine)
    assert current_revision(engine) == head_revision()
    engine.dispose()


def test_the_alias_migration_can_be_rolled_back(tmp_path: Path) -> None:
    """Downgrade keeps the preferred name and drops aliases; upgrade restores."""
    url = f"sqlite+pysqlite:///{(tmp_path / 'alias.db').as_posix()}"
    engine = create_db_engine(url)
    upgrade_schema(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO molecules (cas, preferred_name, created_at, updated_at) "
                "VALUES ('106-28-5', '(E)-farnesol', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
        for name, preferred in (("金合欢醇", 1), ("法尼醇", 0)):
            connection.execute(
                text(
                    "INSERT INTO molecule_names "
                    "(molecule_id, lang, text, source, is_preferred, created_at, updated_at) "
                    "VALUES (1, 'zh', :name, 'review', :preferred, "
                    "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                ),
                {"name": name, "preferred": preferred},
            )

    config = alembic_config(url)
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "7616c083d435")

    columns = {column["name"] for column in inspect(engine).get_columns("molecule_names")}
    assert "is_preferred" not in columns
    with engine.connect() as connection:
        kept = connection.execute(text("SELECT text FROM molecule_names")).scalars().all()
    assert kept == ["金合欢醇"]

    upgrade_schema(engine)

    assert current_revision(engine) == head_revision()
    assert "is_preferred" in {
        column["name"] for column in inspect(engine).get_columns("molecule_names")
    }
    engine.dispose()


def test_in_memory_engine_migrates_the_same_database() -> None:
    """Alembic must use the caller's connection, not open a second :memory: db."""
    engine = create_db_engine("sqlite+pysqlite:///:memory:")

    upgrade_schema(engine)

    assert current_revision(engine) == head_revision()
    assert "molecule_cas_aliases" in _tables(engine)
    engine.dispose()
