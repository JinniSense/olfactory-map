"""molecule names per language

Adds ``molecule_names``: a name in one language plus its provenance, so a Chinese
name this project supplies stays distinguishable from the upstream English name in
``molecules.preferred_name``.

Revision ID: 7616c083d435
Revises: 14159f07ae8b
Create Date: 2026-11-29 20:18:03.562875
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7616c083d435"
down_revision: str | None = "14159f07ae8b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "molecule_names",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("molecule_id", sa.Integer(), nullable=False),
        sa.Column("lang", sa.String(length=8), nullable=False),
        sa.Column("text", sa.String(length=256), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("note", sa.String(length=512), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["molecule_id"], ["molecules.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("molecule_id", "lang", name="uq_molecule_name_lang"),
    )
    with op.batch_alter_table("molecule_names", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_molecule_names_molecule_id"), ["molecule_id"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_molecule_names_text"), ["text"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("molecule_names", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_molecule_names_text"))
        batch_op.drop_index(batch_op.f("ix_molecule_names_molecule_id"))

    op.drop_table("molecule_names")
