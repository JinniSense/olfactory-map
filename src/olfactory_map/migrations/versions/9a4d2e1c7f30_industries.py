"""industries: an axis over molecules, not another source

Two tables: ``industries`` (slug, bilingual name, why the industry smells) and
``molecule_industries`` (which molecule shows up at which process step, with a
note). A molecule may belong to several industries, and to several steps inside
one, hence the ``(molecule_id, industry_id, role)`` uniqueness.

Revision ID: 9a4d2e1c7f30
Revises: 5c2a1f0d7b93
Create Date: 2026-12-06 11:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision: str = "9a4d2e1c7f30"
down_revision: str | None = "5c2a1f0d7b93"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ``init_db`` (create_all) can leave these tables behind on a database that was
    # then stamped at an older revision; creating them again would fail. Alembic
    # records history, not reality, so check reality first.
    existing = set(inspect(op.get_bind()).get_table_names())

    if "industries" not in existing:
        op.create_table(
            "industries",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("slug", sa.String(length=64), nullable=False),
            sa.Column("name_zh", sa.String(length=128), nullable=False),
            sa.Column("name_en", sa.String(length=128), nullable=True),
            sa.Column("summary", sa.Text(), nullable=True),
            sa.Column("reference", sa.Text(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
        )
        op.create_index("ix_industries_slug", "industries", ["slug"], unique=True)

    if "molecule_industries" not in existing:
        op.create_table(
            "molecule_industries",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "molecule_id",
                sa.Integer(),
                sa.ForeignKey("molecules.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "industry_id",
                sa.Integer(),
                sa.ForeignKey("industries.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("role", sa.String(length=128), nullable=False, server_default=""),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.UniqueConstraint(
                "molecule_id", "industry_id", "role", name="uq_molecule_industry_role"
            ),
        )
        op.create_index(
            "ix_molecule_industries_molecule_id", "molecule_industries", ["molecule_id"]
        )
        op.create_index(
            "ix_molecule_industries_industry_id", "molecule_industries", ["industry_id"]
        )


def downgrade() -> None:
    op.drop_index("ix_molecule_industries_industry_id", table_name="molecule_industries")
    op.drop_index("ix_molecule_industries_molecule_id", table_name="molecule_industries")
    op.drop_table("molecule_industries")
    op.drop_index("ix_industries_slug", table_name="industries")
    op.drop_table("industries")
