"""enum columns to plain strings

`recipeingredient.unit`, `recipeingredient.weight_source` and `user.role`
were the last Postgres-native ENUMs. CLAUDE.md's incident rule says
enum-like columns are `native_enum=False`, and these three had never been
converted. On 2026-12-21 the new `handful` unit made every recipe save that
used it fail in production with `invalid input value for enum measureunit`:
the Python enum had the value, the database type did not. The tests did not
catch it because they build the schema with `create_all()`, which makes the
type from the current Python enum, and `alembic check` does not compare enum
values.

As plain strings (validated by the Python enum, as `ingredient.source` and
`recipe.import_source` already are) a new value needs no migration at all.

Revision ID: b2f6c8d4e1a7
Revises: a9d4c7e2b1f6
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "b2f6c8d4e1a7"
down_revision: Union[str, Sequence[str], None] = "a9d4c7e2b1f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (table, column, enum type, the values the type had, nullable)
COLUMNS = (
    ("recipeingredient", "unit", "measureunit", (
        "g", "kg", "mg", "ml", "l", "cup", "tbsp", "dsp", "tsp", "fl_oz", "oz", "lb",
        "piece", "slice", "clove", "bunch", "sprig", "can", "pinch", "to_taste",
    ), True),
    ("recipeingredient", "weight_source", "weightsource", (
        "explicit", "converted", "estimated", "unknown",
    ), False),
    ("user", "role", "userrole", ("admin", "user"), False),
)


def upgrade() -> None:
    bind = op.get_bind()
    for table, column, type_name, values, nullable in COLUMNS:
        if bind.dialect.name == "postgresql":
            op.execute(f'ALTER TABLE "{table}" ALTER COLUMN {column} TYPE VARCHAR(16) USING {column}::text')
            op.execute(f"DROP TYPE IF EXISTS {type_name}")
        else:
            with op.batch_alter_table(table) as batch:
                batch.alter_column(
                    column,
                    existing_type=sa.Enum(*values, name=type_name),
                    type_=sa.String(16),
                    existing_nullable=nullable,
                )


def downgrade() -> None:
    bind = op.get_bind()
    for table, column, type_name, values, nullable in COLUMNS:
        placeholders = ", ".join(f"'{v}'" for v in values)
        # A value added since ("handful") has no old-enum equivalent: a unit
        # can be dropped (the line keeps its text); the NOT NULL columns
        # never gained values.
        if nullable:
            op.execute(f'UPDATE "{table}" SET {column} = NULL WHERE {column} NOT IN ({placeholders})')
        if bind.dialect.name == "postgresql":
            op.execute(f"CREATE TYPE {type_name} AS ENUM ({placeholders})")
            op.execute(
                f'ALTER TABLE "{table}" ALTER COLUMN {column} TYPE {type_name} USING {column}::{type_name}'
            )
        else:
            with op.batch_alter_table(table) as batch:
                batch.alter_column(
                    column,
                    existing_type=sa.String(16),
                    type_=sa.Enum(*values, name=type_name),
                    existing_nullable=nullable,
                )
