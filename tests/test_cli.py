from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import select

from olfactory_map.cli import main
from olfactory_map.config import get_settings
from olfactory_map.db import create_db_engine, create_session_factory, session_scope
from olfactory_map.models import Molecule


@pytest.fixture()
def cli_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Point the CLI at a throwaway database via its environment variable."""
    monkeypatch.setenv(
        "OLFACTORY_MAP_DATABASE_URL", f"sqlite+pysqlite:///{(tmp_path / 'cli.db').as_posix()}"
    )
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def _add_conflicting_molecules(url: str) -> None:
    engine = create_db_engine(url)
    with session_scope(create_session_factory(engine)) as session:
        session.add_all(
            [
                Molecule(cas="71-36-3", preferred_name="butanol"),
                Molecule(cas="78-92-2", preferred_name="butanol"),
            ]
        )
    engine.dispose()


def test_conflicts_writes_an_adjudication_stub(cli_db: Path) -> None:
    assert main(["init-db"]) == 0
    _add_conflicting_molecules(f"sqlite+pysqlite:///{(cli_db / 'cli.db').as_posix()}")

    stub = cli_db / "stub.csv"
    assert main(["conflicts", "--write", str(stub)]) == 0

    lines = stub.read_text(encoding="utf-8").strip().splitlines()
    assert lines[0] == "raw_name,source_db,cas_number,preferred_name"
    assert "butanol,,71-36-3," in lines
    assert "butanol,,78-92-2," in lines


def test_ingest_cli_resolves_names_by_default(cli_db: Path) -> None:
    assert main(["init-db"]) == 0
    export = cli_db / "flavornet.tsv"
    export.write_text("cas\tname\todor_descriptors\n78-92-2\tbutanol\twine\n", encoding="utf-8")

    assert main(["ingest", "flavornet", str(export)]) == 0

    engine = create_db_engine(f"sqlite+pysqlite:///{(cli_db / 'cli.db').as_posix()}")
    with session_scope(create_session_factory(engine)) as session:
        molecule = session.scalar(select(Molecule).where(Molecule.cas == "78-92-2"))
        assert molecule is not None and molecule.preferred_name == "2-butanol"
    engine.dispose()


def test_merge_cli_dry_run_then_commit(cli_db: Path) -> None:
    url = f"sqlite+pysqlite:///{(cli_db / 'cli.db').as_posix()}"
    assert main(["init-db"]) == 0
    engine = create_db_engine(url)
    with session_scope(create_session_factory(engine)) as session:
        session.add_all(
            [
                Molecule(cas="103-26-4", preferred_name="methyl cinnamate", inchi_key="KEY"),
                Molecule(cas="1754-62-7", preferred_name="methyl cinnamate", inchi_key="KEY"),
            ]
        )
    engine.dispose()

    assert main(["merge", "--dry-run"]) == 0
    engine = create_db_engine(url)
    with session_scope(create_session_factory(engine)) as session:
        assert len(session.scalars(select(Molecule)).all()) == 2
    engine.dispose()

    assert main(["merge"]) == 0
    engine = create_db_engine(url)
    with session_scope(create_session_factory(engine)) as session:
        molecules = session.scalars(select(Molecule)).all()
        assert [m.cas for m in molecules] == ["103-26-4"]
    engine.dispose()


def test_ingest_cli_can_skip_resolution(cli_db: Path) -> None:
    assert main(["init-db"]) == 0
    export = cli_db / "flavornet.tsv"
    export.write_text("cas\tname\todor_descriptors\n78-92-2\tbutanol\twine\n", encoding="utf-8")

    assert main(["ingest", "flavornet", str(export), "--no-resolve"]) == 0

    engine = create_db_engine(f"sqlite+pysqlite:///{(cli_db / 'cli.db').as_posix()}")
    with session_scope(create_session_factory(engine)) as session:
        molecule = session.scalar(select(Molecule).where(Molecule.cas == "78-92-2"))
        assert molecule is not None and molecule.preferred_name == "butanol"
    engine.dispose()
