"""one name per language, several names per molecule

Allows a molecule to carry aliases next to its preferred name: the
``(molecule_id, lang)`` unique constraint becomes ``(molecule_id, lang, text)``
plus a partial unique index that permits only one preferred row per language.

Revision ID: 5c2a1f0d7b93
Revises: 7616c083d435
Create Date: 2026-11-29 23:20:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5c2a1f0d7b93"
down_revision: str | None = "7616c083d435"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("molecule_names", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("is_preferred", sa.Boolean(), server_default=sa.false(), nullable=False)
        )
        batch_op.drop_constraint("uq_molecule_name_lang", type_="unique")
        batch_op.create_unique_constraint("uq_molecule_name_text", ["molecule_id", "lang", "text"])
        batch_op.create_index(
            "uq_molecule_name_preferred",
            ["molecule_id", "lang"],
            unique=True,
            sqlite_where=sa.text("is_preferred = 1"),
            postgresql_where=sa.text("is_preferred"),
        )

    # Every name that existed before this migration was the only one for its
    # molecule, so it becomes the preferred one. Bound as a parameter: a literal 1
    # is right for SQLite and wrong for a Postgres boolean column.
    op.execute(
        sa.text("UPDATE molecule_names SET is_preferred = :preferred").bindparams(preferred=True)
    )


def downgrade() -> None:
    with op.batch_alter_table("molecule_names", schema=None) as batch_op:
        batch_op.drop_index("uq_molecule_name_preferred")
        batch_op.drop_constraint("uq_molecule_name_text", type_="unique")
        batch_op.drop_column("is_preferred")
    # Aliases cannot survive the narrower constraint: keep the preferred one.
    op.execute(
        """
        DELETE FROM molecule_names
        WHERE id NOT IN (
            SELECT MIN(id) FROM molecule_names GROUP BY molecule_id, lang
        )
        """
    )
    with op.batch_alter_table("molecule_names", schema=None) as batch_op:
        batch_op.create_unique_constraint("uq_molecule_name_lang", ["molecule_id", "lang"])
