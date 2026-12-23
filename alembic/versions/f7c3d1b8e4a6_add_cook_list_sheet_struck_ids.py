"""add cooklist.sheet_struck_ids and cooklist.sheet_date

Which ticked-off recipes are struck through in the Google Sheet's recipes tab,
and the date each list's block was written with (backend/recipes_sheet.py).
Both start empty: the next sheet sync strikes the recipes already ticked, and
a list with no recorded date is looked up by its cook_date, as before.

Revision ID: f7c3d1b8e4a6
Revises: c5a1e9d3f7b2
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "f7c3d1b8e4a6"
down_revision: Union[str, Sequence[str], None] = "c5a1e9d3f7b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("cooklist", sa.Column("sheet_struck_ids", sa.JSON(), nullable=True))
    op.add_column("cooklist", sa.Column("sheet_date", sa.Date(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("cooklist") as batch:
        batch.drop_column("sheet_date")
        batch.drop_column("sheet_struck_ids")
