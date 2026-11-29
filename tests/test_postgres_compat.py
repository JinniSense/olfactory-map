"""Statements must compile for Postgres, not just SQLite.

The suite runs on SQLite by default, so without this check a query written against
SQLite could reach production and fail there. Compiling every statement the app
issues with the PostgreSQL dialect catches backend-specific SQL (functions, casts,
`||` concatenation, boolean handling) without needing a server.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateIndex, CreateTable

from olfactory_map.models import (
    Base,
    Descriptor,
    DescriptorConcept,
    Molecule,
    MoleculeCas,
    MoleculeDescriptor,
    SensorResponseCurve,
    Source,
    SourceRecord,
)
from olfactory_map.services.audit import AuditReport, NameConflict
from olfactory_map.services.search import MoleculeFilter, _base_query
from olfactory_map.services.vocabulary import seed_vocabulary

DIALECT = postgresql.dialect()


def _sql(statement) -> str:
    return str(statement.compile(dialect=DIALECT, compile_kwargs={"literal_binds": True}))


def test_every_table_compiles_for_postgresql() -> None:
    ddl = []
    for table in Base.metadata.sorted_tables:
        ddl.append(_sql(CreateTable(table)))
        for index in table.indexes:
            ddl.append(_sql(CreateIndex(index)))

    assert len(ddl) >= len(Base.metadata.sorted_tables)
    # Guard against accidental SQLite-only types sneaking into the models.
    joined = "\n".join(ddl)
    assert "AUTOINCREMENT" not in joined
    assert "JSONB" not in joined  # plain JSON keeps SQLite/Postgres compatible


@pytest.mark.parametrize(
    "flt",
    [
        MoleculeFilter(q="vanillin"),
        MoleculeFilter(q="121-33-5"),
        MoleculeFilter(q="benzene", limit=5, offset=10),
        MoleculeFilter(descriptor="vanilla"),
        MoleculeFilter(descriptor="香草", lang="zh"),
        MoleculeFilter(source="flavornet"),
        MoleculeFilter(q="rose", descriptor="rose", source="tgsc", lang="en"),
    ],
)
def test_search_queries_compile_for_postgresql(session: Session, flt: MoleculeFilter) -> None:
    sql = _sql(_base_query(session, flt))

    assert "SELECT" in sql
    assert "molecules" in sql


def test_concept_search_compiles_for_postgresql(session: Session) -> None:
    seed_vocabulary(session)

    sql = _sql(_base_query(session, MoleculeFilter(concept="floral", lang="zh")))

    assert "descriptor_concepts" in sql or "descriptors" in sql


def test_unknown_concept_short_circuits_without_invalid_sql(session: Session) -> None:
    sql = _sql(_base_query(session, MoleculeFilter(concept="does-not-exist")))

    # An unknown concept yields an empty result, not a malformed query.
    assert "false" in sql.lower()


def test_aggregate_queries_compile_for_postgresql() -> None:
    """The stats/audit aggregates use counts, case() and distinct."""
    statements = [
        select(Source.slug, Source.name).join(
            SourceRecord, SourceRecord.source_id == Source.id, isouter=True
        ),
        select(Molecule.inchi_key, Molecule.cas).where(Molecule.inchi_key.is_not(None)),
        select(MoleculeCas.cas).where(MoleculeCas.molecule_id == Molecule.id),
        select(Descriptor.concept_id).where(Descriptor.concept_id.is_not(None)),
        select(SensorResponseCurve.sensor_id).where(SensorResponseCurve.model == "power_law"),
        select(Molecule.id).where(Molecule.preferred_name.ilike("%rose%")),
        select(DescriptorConcept.slug).where(DescriptorConcept.slug == "floral"),
        select(Molecule.id).join(MoleculeDescriptor, MoleculeDescriptor.molecule_id == Molecule.id),
    ]

    for statement in statements:
        assert "SELECT" in _sql(statement)


def test_audit_dataclasses_are_backend_independent() -> None:
    """Reports are plain data, so nothing in them can be SQLite-flavoured."""
    conflict = NameConflict(name="butanol", entries=())
    report = AuditReport(name_conflicts=[conflict])

    assert report.name_conflicts[0].cas_numbers == ()


def test_suite_engine_matches_the_requested_backend(engine: Engine, backend_name: str) -> None:
    """Guard against a Postgres run silently falling back to SQLite.

    Without this, ``OLFACTORY_MAP_TEST_POSTGRES_URL`` could be ignored (typo, env
    not exported) and the suite would report green while never touching Postgres.
    """
    assert engine.dialect.name == backend_name


def test_test_database_url_moves_off_the_development_database(
    isolate_url: Callable[[str], str],
) -> None:
    """The suite drops every table, so it must never open the real database."""
    development = "postgresql+psycopg://olfactory:olfactory@127.0.0.1:5433/olfactory_map"

    assert isolate_url(development) == (
        "postgresql+psycopg://olfactory:olfactory@127.0.0.1:5433/olfactory_map_test"
    )
    # Already isolated: leave the chosen database alone.
    isolated = "postgresql+psycopg://olfactory:olfactory@127.0.0.1:5433/olfactory_map_test"
    assert isolate_url(isolated) == isolated


def test_suite_runs_in_the_isolated_database(suite_database_name: str, backend_name: str) -> None:
    if backend_name == "sqlite":
        assert suite_database_name == ""
    else:
        assert suite_database_name.endswith("_test")
