"""add cooklist.sheet_recipe_ids

The recipes of a cooking list already written to the Google Sheet's recipes
tab (backend/recipes_sheet.py). Every existing list is marked as written
with the recipes it has now: the tab starts with the lists made from here
on, rather than the first edit of an old list copying all of it in.

Revision ID: c5a1e9d3f7b2
Revises: b2f6c8d4e1a7
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "c5a1e9d3f7b2"
down_revision: Union[str, Sequence[str], None] = "b2f6c8d4e1a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("cooklist", sa.Column("sheet_recipe_ids", sa.JSON(), nullable=True))
    bind = op.get_bind()
    cooklist = sa.table("cooklist", sa.column("id", sa.Integer), sa.column("sheet_recipe_ids", sa.JSON))
    members: dict[int, list[int]] = {}
    for list_id, recipe_id in bind.execute(
        sa.text("SELECT cook_list_id, recipe_id FROM cooklistrecipe ORDER BY cook_list_id, position, id")
    ):
        members.setdefault(list_id, []).append(recipe_id)
    for (list_id,) in bind.execute(sa.text("SELECT id FROM cooklist")):
        bind.execute(
            cooklist.update().where(cooklist.c.id == list_id).values(sheet_recipe_ids=members.get(list_id, []))
        )


def downgrade() -> None:
    with op.batch_alter_table("cooklist") as batch:
        batch.drop_column("sheet_recipe_ids")
